"""Command line entry points used by `uv run`."""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from gtm_agents.config import CHEAPER_MODEL, DEFAULT_MODEL, get_settings
from gtm_agents.errors import ConfigurationError, CRMError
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
        "Commands: gtm-generate, gtm-lose, gtm-eval, gtm-deal, gtm-slack, gtm-serve\n"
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
    parser.add_argument(
        "--source",
        choices=("auto", "file", "hubspot"),
        default="auto",
        help="auto reads HubSpot when HUBSPOT_TOKEN is set, otherwise the JSON file.",
    )
    parser.add_argument("--as-of", default=DEFAULT_AS_OF.isoformat())
    parser.add_argument("--window-days", type=int, default=7)
    parser.add_argument("--database-url", default=None)
    parser.add_argument(
        "--dry-run",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Print Slack Block Kit to stdout. --no-dry-run posts when a token is set.",
    )
    parser.add_argument("--resume", default=None, help="Thread id of a paused CRM write.")
    parser.add_argument("--approve", action="store_true")
    parser.add_argument("--reject", action="store_true")
    parser.add_argument(
        "--checkpoint",
        default=None,
        help="Sqlite file for a paused write. Defaults to CHECKPOINT_PATH.",
    )
    args = parser.parse_args(argv)
    settings = get_settings()
    apply_tracing(settings)
    from gtm_agents.crm.select import crm_backend

    try:
        backend = crm_backend(settings, args.source)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    path = Path(args.input)
    if backend == "file" and not path.exists():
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
    if args.resume and args.approve and args.reject:
        print("Pass either --approve or --reject.", file=sys.stderr)
        return 1
    if args.resume and not args.approve and not args.reject:
        print("Pass --approve or --reject with --resume.", file=sys.stderr)
        return 1
    from gtm_agents.checkpoints import Checkpoint
    from gtm_agents.crm.select import open_crm
    from gtm_agents.lose_bot.graph import build_lose_graph, window_bounds
    from gtm_agents.lose_bot.service import resume_lose_bot, run_lose_bot

    crm = open_crm(settings, source=backend)
    try:
        if backend == "hubspot":
            start, end = window_bounds(args.as_of, args.window_days)
            deals = crm.list_closed_deals(since=start.isoformat(), until=end.isoformat())
            print(
                f"CRM: hubspot. Closed deals in {start.isoformat()}..{end.isoformat()}: "
                f"{len(deals)}.",
                file=sys.stderr,
            )
        else:
            deals = load_deals(path)
            print(f"CRM: file. Deals loaded: {len(deals)}.", file=sys.stderr)
        checkpoint_path = args.checkpoint or settings.checkpoint_path
        if checkpoint_path is None and (args.resume or settings.crm_writeback_enabled):
            checkpoint_path = "data/checkpoints.sqlite"
        holder = Checkpoint(checkpoint_path)
        graph = build_lose_graph(checkpointer=holder.saver)
        try:
            if args.resume:
                result = resume_lose_bot(
                    graph=graph,
                    thread_id=args.resume,
                    approved=args.approve,
                    crm=crm,
                )
            else:
                result = run_lose_bot(
                    deals,
                    settings=settings,
                    as_of=args.as_of,
                    window_days=args.window_days,
                    dry_run=args.dry_run,
                    emit_stdout=True,
                    database_url=args.database_url,
                    crm=crm,
                    graph=graph,
                )
        finally:
            holder.close()
    except (ConfigurationError, CRMError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        close = getattr(crm, "close", None)
        if close is not None:
            close()
    print(
        f"Extractor: {result['extractor']}. Signals stored: {result['signals_written']}. "
        f"Write-back: {result['writeback_status']}. Thread: {result['thread_id']}.",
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


def slack_main(argv: list[str] | None = None) -> int:
    """Socket Mode listener for the write-back buttons. Blocks until interrupted."""
    parser = argparse.ArgumentParser(description="Listen for CRM write-back buttons.")
    parser.add_argument("--input", default="data/synthetic/deals.json")
    parser.add_argument("--checkpoint", default=None)
    args = parser.parse_args(argv)
    settings = get_settings()
    if not settings.slack_bot_token or not settings.slack_app_token:
        print("SLACK_BOT_TOKEN and SLACK_APP_TOKEN are required.", file=sys.stderr)
        return 1
    path = args.checkpoint or settings.checkpoint_path
    if not path:
        print("CHECKPOINT_PATH is required so a button can resume the write.", file=sys.stderr)
        return 1
    from gtm_agents.crm.select import crm_backend

    backend = crm_backend(settings)
    deals = []
    if backend == "file" and Path(args.input).exists():
        deals = load_deals(Path(args.input))
    from slack_bolt import App
    from slack_bolt.adapter.socket_mode import SocketModeHandler

    from gtm_agents.deal_bot.service import run_deal_bot
    from gtm_agents.lose_bot.graph import build_lose_graph, window_bounds
    from gtm_agents.lose_bot.service import run_lose_bot
    from gtm_agents.slack.actions import resume_paused_write
    from gtm_agents.slack.flow import register_workspace_handlers

    app = App(token=settings.slack_bot_token, token_verification_enabled=False)

    def run_lose():
        from gtm_agents.checkpoints import Checkpoint
        from gtm_agents.crm.select import open_crm

        holder = Checkpoint(path)
        crm = open_crm(settings, deals, source=backend)
        try:
            graph = build_lose_graph(checkpointer=holder.saver)
            if backend == "hubspot":
                as_of = date.today().isoformat()
                start, end = window_bounds(as_of, 7)
                live = crm.list_closed_deals(since=start.isoformat(), until=end.isoformat())
            else:
                as_of = settings.sample_as_of
                live = deals
            return run_lose_bot(
                live,
                settings=settings,
                as_of=as_of,
                dry_run=True,
                emit_stdout=False,
                crm=crm,
                graph=graph,
            )
        finally:
            close = getattr(crm, "close", None)
            if close is not None:
                close()
            holder.close()

    def run_deal(deal_id: str):
        from gtm_agents.crm.select import open_crm

        deal = next((item for item in deals if item.id == deal_id), None)
        if deal is None and backend == "hubspot":
            crm = open_crm(settings, source="hubspot")
            try:
                deal = crm.get_deal(deal_id)
            finally:
                crm.close()
        if deal is None:
            return None
        return run_deal_bot(deal, as_of=settings.sample_as_of)

    def resume(thread_id: str, approved: bool) -> dict:
        from gtm_agents.crm.select import open_crm

        crm = open_crm(settings, deals, source=backend)
        try:
            return resume_paused_write(
                thread_id,
                approved,
                deals=deals,
                settings=settings,
                checkpoint_path=path,
                crm=crm,
            )
        finally:
            close = getattr(crm, "close", None)
            if close is not None:
                close()

    register_workspace_handlers(app, run_lose=run_lose, run_deal=run_deal, resume=resume)
    print("Listening for /gtm-lose, /gtm-deal, and write-back buttons.", file=sys.stderr)
    SocketModeHandler(app, settings.slack_app_token).start()
    return 0


def deal_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Review one open deal against stored losses.")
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
