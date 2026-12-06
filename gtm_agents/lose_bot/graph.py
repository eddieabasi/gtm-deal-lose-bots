"""Lose bot StateGraph.

load deals -> extract reasons -> cluster -> persist risk signals -> digest -> Slack
-> optional CRM write-back.

Write-back is off unless CRM_WRITEBACK_ENABLED is set. When it is on, the last
node calls interrupt() and does not touch the CRM until a resume approves it.
"""

import logging
from datetime import date, timedelta

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import ValidationError

from gtm_agents.config import get_settings
from gtm_agents.domain import Deal, parse_day
from gtm_agents.embeddings import build_embeddings
from gtm_agents.lose_bot.cluster import cluster_extractions
from gtm_agents.lose_bot.extract import attach_deal, build_extractor
from gtm_agents.lose_bot.state import LoseBotState
from gtm_agents.memory.store import RiskSignalStore
from gtm_agents.slack.blocks import build_digest, validate_blocks, with_footer
from gtm_agents.slack.delivery import deliver_message

logger = logging.getLogger(__name__)


def window_bounds(as_of: str, window_days: int) -> tuple[date, date]:
    if window_days < 1 or window_days > 366:
        raise ValueError("window_days must be between 1 and 366.")
    end = parse_day(as_of)
    if end is None:
        raise ValueError("as_of must be an ISO date.")
    start = end - timedelta(days=window_days - 1)
    return start, end


def _in_window(deal: dict, start: date, end: date) -> bool:
    if deal.get("outcome") not in {"won", "lost"}:
        return False
    closed = parse_day(deal.get("close_date"))
    if closed is None:
        return False
    return start <= closed <= end


def load_deals(state: LoseBotState) -> dict:
    errors = list(state.get("errors") or [])
    try:
        start, end = window_bounds(state.get("as_of") or "", int(state.get("window_days") or 7))
    except (TypeError, ValueError) as exc:
        errors.append(str(exc))
        return {"period_start": "", "period_end": "", "deals": [], "errors": errors}
    selected = [deal for deal in state.get("deals") or [] if _in_window(deal, start, end)]
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "deals": selected,
        "errors": errors,
    }


def extract_reasons(state: LoseBotState, config) -> dict:
    configurable = (config or {}).get("configurable") or {}
    extractor = configurable.get("extractor") or build_extractor(get_settings())
    extractions: list[dict] = []
    errors = list(state.get("errors") or [])
    for raw in state.get("deals") or []:
        if not isinstance(raw, dict):
            errors.append("skipped a deal that was not an object")
            continue
        try:
            deal = Deal.model_validate(raw)
        except ValidationError:
            errors.append(f"skipped invalid deal {raw.get('id') or '(missing id)'}")
            continue
        try:
            extraction = extractor.extract(deal)
        except Exception as exc:  # one bad deal should not drop the week
            logger.warning("extraction failed for %s", deal.id, exc_info=True)
            errors.append(f"{deal.id}: extraction failed ({type(exc).__name__})")
            continue
        extractions.append(attach_deal(deal, extraction))
    return {
        "extractions": extractions,
        "extractor_name": getattr(extractor, "name", "unknown"),
        "errors": errors,
    }


def cluster_patterns(state: LoseBotState) -> dict:
    return {"clusters": cluster_extractions(state.get("extractions") or [])}


def persist_signals(state: LoseBotState) -> dict:
    settings = get_settings()
    url = state.get("database_url") or settings.database_url
    signals = []
    for item in state.get("extractions") or []:
        if item.get("outcome") != "lost" or not item.get("primary_reason"):
            continue
        signals.append(
            {
                "id": f"{item['deal_id']}:{item['primary_reason']}",
                "deal_id": item["deal_id"],
                "account": item.get("account"),
                "segment": item.get("segment"),
                "industry": item.get("industry"),
                "competitor": item.get("competitor"),
                "stage": item.get("stage"),
                "primary_reason": item["primary_reason"],
                "secondary_reasons": item.get("secondary_reasons") or [],
                "summary": item.get("summary"),
                "evidence": item.get("evidence") or [],
                "risk_signals": item.get("risk_signals") or [],
                "amount": item.get("amount") or 0,
                "close_date": item.get("close_date"),
            }
        )
    store: RiskSignalStore | None = None
    try:
        store = RiskSignalStore(url, build_embeddings(settings))
        written = store.upsert(signals)
        return {"signals_written": written}
    except Exception as exc:
        # The digest is still useful when the store is down. Do not include the
        # exception text: database URLs can carry credentials.
        logger.warning("risk-signal store failed", exc_info=True)
        errors = list(state.get("errors") or [])
        errors.append(f"risk-signal store failed ({type(exc).__name__})")
        return {"signals_written": 0, "errors": errors}
    finally:
        if store is not None:
            store.close()


def compose_digest(state: LoseBotState) -> dict:
    clusters = state.get("clusters") or cluster_extractions([])
    readable, fallback, blocks = build_digest(
        clusters,
        period_start=state.get("period_start") or "",
        period_end=state.get("period_end") or "",
        run_id=state.get("run_id") or "run",
    )
    return {"digest_text": readable, "slack_text": fallback, "slack_blocks": blocks}


def deliver(state: LoseBotState) -> dict:
    settings = get_settings()
    blocks = list(state.get("slack_blocks") or [])
    writeback = (
        "enabled"
        if state.get("writeback_enabled") and settings.crm_writeback_enabled
        else "disabled"
    )
    footer = (
        f"Extractor: {state.get('extractor_name') or 'unknown'}"
        f" · CRM write-back: {writeback}"
        f" · Risk signals stored: {state.get('signals_written') or 0}"
    )
    blocks = with_footer(blocks, run_id=state.get("run_id") or "run", footer=footer)
    validate_blocks(blocks)
    payload = {"text": state.get("slack_text") or "Win-loss digest", "blocks": blocks}
    # Server policy wins. Graph state cannot post while SLACK_DRY_RUN is true.
    dry_run = bool(state.get("dry_run", True)) or settings.slack_dry_run
    result = deliver_message(
        payload,
        settings,
        emit_stdout=bool(state.get("emit_stdout")),
        dry_run=dry_run,
        digest_text=state.get("digest_text") or "",
    )
    status = "dry_run" if result.get("dry_run") else "posted"
    return {"slack_blocks": blocks, "delivery_status": status}


def _proposal(state: LoseBotState) -> dict:
    updates = []
    for item in state.get("extractions") or []:
        if item.get("outcome") != "lost" or not item.get("primary_reason"):
            continue
        summary = (item.get("summary") or "")[:500]
        updates.append(
            {
                "deal_id": item["deal_id"],
                "properties": {
                    "loss_reason_primary": str(item["primary_reason"]),
                    "loss_competitor": item.get("competitor") or "",
                    "loss_summary": summary,
                    "loss_stage": item.get("stage") or "",
                    "loss_segment": item.get("segment") or "",
                    # The deal card shows this property, not the custom loss_* fields.
                    "closed_lost_reason": summary or str(item["primary_reason"]),
                },
            }
        )
    return {
        "action": "crm_writeback",
        "message": "Approve writing loss-reason properties back to the CRM?",
        "deal_updates": updates,
    }


def crm_writeback(state: LoseBotState, config) -> dict:
    """Pause for a human before any CRM write. No write happens on the first pass.

    The server flag is checked before the pause so a disabled deployment never
    stops for approval, and again after approval so a flag flipped in between
    cannot be written. A single deal failure is recorded and the rest continue.
    """
    settings = get_settings()
    if not state.get("writeback_enabled") or not settings.crm_writeback_enabled:
        return {"writeback_status": "disabled"}
    proposal = _proposal(state)
    if not proposal["deal_updates"]:
        return {"writeback_status": "nothing_to_write", "writeback_proposal": proposal}
    crm = ((config or {}).get("configurable") or {}).get("crm")
    if crm is not None and getattr(crm, "writes_enabled", False) is False:
        errors = list(state.get("errors") or [])
        errors.append("CRM adapter has writes disabled.")
        return {
            "writeback_status": "error",
            "writeback_proposal": proposal,
            "errors": errors,
        }
    decision = interrupt(proposal)
    if not get_settings().crm_writeback_enabled:
        return {"writeback_status": "disabled", "writeback_proposal": proposal}
    approved = isinstance(decision, dict) and decision.get("approved") is True
    if not approved:
        return {"writeback_status": "rejected", "writeback_proposal": proposal}
    if crm is None:
        errors = list(state.get("errors") or [])
        errors.append("No CRM adapter was configured for write-back.")
        return {
            "writeback_status": "error",
            "writeback_proposal": proposal,
            "errors": errors,
        }
    errors = list(state.get("errors") or [])
    written = 0
    for update in proposal["deal_updates"]:
        try:
            crm.update_deal_properties(update["deal_id"], update["properties"])
            written += 1
        except Exception as exc:
            logger.warning("CRM write failed for %s", update["deal_id"], exc_info=True)
            errors.append(f"{update['deal_id']}: write failed ({type(exc).__name__})")
    total = len(proposal["deal_updates"])
    if written == total:
        status = "written"
    elif written == 0:
        status = "error"
    else:
        status = "partial"
    return {"writeback_status": status, "writeback_proposal": proposal, "errors": errors}


def build_lose_graph(checkpointer=None):
    builder = StateGraph(LoseBotState)
    builder.add_node("load_deals", load_deals)
    builder.add_node("extract_reasons", extract_reasons)
    builder.add_node("cluster_patterns", cluster_patterns)
    builder.add_node("persist_signals", persist_signals)
    builder.add_node("compose_digest", compose_digest)
    builder.add_node("deliver", deliver)
    builder.add_node("crm_writeback", crm_writeback)
    builder.add_edge(START, "load_deals")
    builder.add_edge("load_deals", "extract_reasons")
    builder.add_edge("extract_reasons", "cluster_patterns")
    builder.add_edge("cluster_patterns", "persist_signals")
    builder.add_edge("persist_signals", "compose_digest")
    builder.add_edge("compose_digest", "deliver")
    builder.add_edge("deliver", "crm_writeback")
    builder.add_edge("crm_writeback", END)
    return builder.compile(checkpointer=checkpointer)


# Compiled without a checkpointer so LangSmith Agent Server can inject its own.
graph = build_lose_graph()
