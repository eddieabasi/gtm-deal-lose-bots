"""Command line entry points used by `uv run`."""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from gtm_agents.config import CHEAPER_MODEL, DEFAULT_MODEL, get_settings
from gtm_agents.crm.memory import MemoryCRM
from gtm_agents.errors import ConfigurationError
from gtm_agents.synthetic.generator import (
    DEFAULT_AS_OF,
    DEFAULT_COUNT,
    DEFAULT_SEED,
    generate_deals,
    load_deals,
    write_deals,
)
from gtm_agents.tracing import apply_tracing


def help_main() -> int:
    print(
        "Commands: gtm-generate, gtm-lose, gtm-eval, gtm-deal, gtm-serve\n"
        f"Default model: {DEFAULT_MODEL}. Cheaper option: {CHEAPER_MODEL}."
    )
    return 0


def generate_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write a fictional CRM week to JSON.")
    parser.add_argument("--output", default="data/synthetic/deals.json")
    parser.add_argument("--golden", default=None, help="Also write lost deals with labels.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    parser.add_argument("--as-of", default=DEFAULT_AS_OF.isoformat())
    parser.add_argument("--window-days", type=int, default=7)
    args = parser.parse_args(argv)
    as_of = date.fromisoformat(args.as_of)
    deals = generate_deals(
        seed=args.seed, count=args.count, as_of=as_of, window_days=args.window_days
    )
    output = Path(args.output)
    write_deals(output, deals)
    lost = [deal for deal in deals if deal.outcome == "lost"]
    print(
        f"Wrote {len(deals)} deals ({len(lost)} lost, "
        f"{sum(deal.outcome == 'won' for deal in deals)} won, "
        f"{sum(deal.outcome == 'open' for deal in deals)} open) to {output}",
        file=sys.stderr,
    )
    if args.golden:
        golden = Path(args.golden)
        write_deals(golden, lost)
        print(f"Wrote {len(lost)} labeled lost deals to {golden}", file=sys.stderr)
    return 0


def lose_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Lose bot and print a win-loss digest.")
    parser.add_argument("--input", default="data/synthetic/deals.json")
    parser.add_argument("--as-of", default=DEFAULT_AS_OF.isoformat())
    parser.add_argument("--window-days", type=int, default=7)
    parser.add_argument("--database-url", default=None)
    parser.add_argument(
        "--dry-run",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Print Slack Block Kit to stdout. --no-dry-run posts when a token is set.",
    )
    args = parser.parse_args(argv)
    settings = get_settings()
    apply_tracing(settings)
    path = Path(args.input)
    if not path.exists():
        print(f"Input not found: {path}. Run gtm-generate first.", file=sys.stderr)
        return 1
    if not args.dry_run:
        if settings.slack_dry_run:
            print(
                "Refusing to post because SLACK_DRY_RUN is true. "
                "Set SLACK_DRY_RUN=false to allow --no-dry-run.",
                file=sys.stderr,
            )
            return 1
        if not settings.slack_bot_token or not settings.slack_channel_id:
            print("SLACK_BOT_TOKEN and SLACK_CHANNEL_ID are required to post.", file=sys.stderr)
            return 1
    deals = load_deals(path)
    from gtm_agents.lose_bot.service import run_lose_bot

    crm = MemoryCRM(deals, writes_enabled=settings.crm_writeback_enabled)
    try:
        result = run_lose_bot(
            deals,
            settings=settings,
            as_of=args.as_of,
            window_days=args.window_days,
            dry_run=args.dry_run,
            emit_stdout=True,
            database_url=args.database_url,
            crm=crm,
        )
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(
        f"Extractor: {result['extractor']}. Signals stored: {result['signals_written']}. "
        f"Write-back: {result['writeback_status']}.",
        file=sys.stderr,
    )
    if result["errors"]:
        print(f"Errors: {len(result['errors'])}", file=sys.stderr)
    return 0


def eval_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Score the loss-reason extractor on the golden set."
    )
    parser.add_argument("--golden", default=None)
    parser.add_argument("--extractor", choices=("heuristic", "llm"), default="heuristic")
    args = parser.parse_args(argv)
    from gtm_agents.evals.harness import load_golden, run_eval
    from gtm_agents.lose_bot.extract import build_extractor

    settings = get_settings()
    path = Path(args.golden) if args.golden else None
    deals = load_golden(path)
    if args.extractor == "llm":
        settings.gtm_extractor = "llm"
        try:
            extractor = build_extractor(settings)
        except ConfigurationError as exc:
            print(str(exc), file=sys.stderr)
            return 1
    else:
        extractor = build_extractor(settings) if settings.gtm_extractor == "heuristic" else None
        if extractor is None or getattr(extractor, "name", "") != "heuristic":
            from gtm_agents.lose_bot.extract import HeuristicExtractor

            extractor = HeuristicExtractor()
    report = run_eval(deals, extractor)
    print(report.render())
    return 1 if report.mismatches else 0


def deal_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Deal bot stub for one deal.")
    parser.add_argument("--input", default="data/synthetic/deals.json")
    parser.add_argument("--deal-id", default="deal_open_price")
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args(argv)
    path = Path(args.input)
    if not path.exists():
        print(f"Input not found: {path}. Run gtm-generate first.", file=sys.stderr)
        return 1
    deals = load_deals(path)
    deal = next((item for item in deals if item.id == args.deal_id), None)
    if deal is None:
        print(f"No deal {args.deal_id} in {path}.", file=sys.stderr)
        return 1
    from gtm_agents.deal_bot.service import run_deal_bot

    result = run_deal_bot(deal, database_url=args.database_url)
    print(json.dumps(result, indent=2))
    return 0


def serve_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the FastAPI app.")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args(argv)
    import os

    import uvicorn

    port = args.port if args.port is not None else int(os.environ.get("PORT", "8080"))
    uvicorn.run("gtm_agents.api.app:app", host=args.host, port=port)
    return 0
