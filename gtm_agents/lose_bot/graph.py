"""Lose bot StateGraph.

load deals -> extract reasons -> cluster -> persist risk signals -> digest -> Slack
-> optional CRM write-back.

Write-back is off unless CRM_WRITEBACK_ENABLED is set. When it is on, the last
node calls interrupt() and does not touch the CRM until a resume approves it.
"""

from datetime import date, timedelta

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from gtm_agents.config import get_settings
from gtm_agents.domain import Deal
from gtm_agents.embeddings import build_embeddings
from gtm_agents.lose_bot.cluster import cluster_extractions
from gtm_agents.lose_bot.extract import attach_deal, build_extractor
from gtm_agents.lose_bot.state import LoseBotState
from gtm_agents.memory.store import RiskSignalStore
from gtm_agents.slack.blocks import build_digest, validate_blocks, with_footer
from gtm_agents.slack.delivery import deliver_message


def window_bounds(as_of: str, window_days: int) -> tuple[str, str]:
    end = date.fromisoformat(as_of)
    start = end - timedelta(days=window_days - 1)
    return start.isoformat(), end.isoformat()


def _in_window(deal: dict, start: str, end: str) -> bool:
    if deal.get("outcome") not in {"won", "lost"}:
        return False
    close_date = deal.get("close_date") or ""
    return start <= close_date <= end


def load_deals(state: LoseBotState) -> dict:
    start, end = window_bounds(state["as_of"], int(state.get("window_days") or 7))
    selected = [deal for deal in state.get("deals") or [] if _in_window(deal, start, end)]
    return {"period_start": start, "period_end": end, "deals": selected}


def extract_reasons(state: LoseBotState, config) -> dict:
    configurable = (config or {}).get("configurable") or {}
    extractor = configurable.get("extractor") or build_extractor(get_settings())
    extractions: list[dict] = []
    errors = list(state.get("errors") or [])
    for raw in state.get("deals") or []:
        deal = Deal.model_validate(raw)
        try:
            extraction = extractor.extract(deal)
        except Exception as exc:  # one bad deal should not drop the week
            errors.append(f"{deal.id}: {exc}")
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
    store = RiskSignalStore(url, build_embeddings(settings))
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
    written = store.upsert(signals)
    return {"signals_written": written}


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
    # Callers opt out of dry-run explicitly. The default is to print, not post.
    dry_run = bool(state.get("dry_run", True))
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
        updates.append(
            {
                "deal_id": item["deal_id"],
                "properties": {
                    "loss_reason_primary": str(item["primary_reason"]),
                    "loss_competitor": item.get("competitor") or "",
                    "loss_summary": (item.get("summary") or "")[:500],
                    "loss_stage": item.get("stage") or "",
                    "loss_segment": item.get("segment") or "",
                },
            }
        )
    return {
        "action": "crm_writeback",
        "message": "Approve writing loss-reason properties back to the CRM?",
        "deal_updates": updates,
    }


def crm_writeback(state: LoseBotState, config) -> dict:
    """Pause for a human before any CRM write. No write happens on the first pass."""
    settings = get_settings()
    if not state.get("writeback_enabled") or not settings.crm_writeback_enabled:
        return {"writeback_status": "disabled"}
    proposal = _proposal(state)
    if not proposal["deal_updates"]:
        return {"writeback_status": "nothing_to_write", "writeback_proposal": proposal}
    decision = interrupt(proposal)
    approved = isinstance(decision, dict) and decision.get("approved") is True
    if not approved:
        return {"writeback_status": "rejected", "writeback_proposal": proposal}
    crm = ((config or {}).get("configurable") or {}).get("crm")
    if crm is None:
        errors = list(state.get("errors") or [])
        errors.append("No CRM adapter was configured for write-back.")
        return {
            "writeback_status": "error",
            "writeback_proposal": proposal,
            "errors": errors,
        }
    for update in proposal["deal_updates"]:
        crm.update_deal_properties(update["deal_id"], update["properties"])
    return {"writeback_status": "written", "writeback_proposal": proposal}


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
