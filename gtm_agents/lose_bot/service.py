"""Run and resume the Lose bot. Used by the CLI and the API."""

from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from gtm_agents.config import Settings, get_settings
from gtm_agents.domain import Deal
from gtm_agents.tracing import apply_tracing


def run_lose_bot(
    deals: list[Deal],
    *,
    settings: Settings | None = None,
    as_of: str,
    window_days: int = 7,
    dry_run: bool = True,
    emit_stdout: bool = False,
    database_url: str | None = None,
    writeback_enabled: bool | None = None,
    crm=None,
    extractor=None,
    graph=None,
    checkpointer=None,
    thread_id: str | None = None,
) -> dict:
    settings = settings or get_settings()
    apply_tracing(settings)
    if graph is None:
        from gtm_agents.lose_bot.graph import build_lose_graph

        if checkpointer is None:
            checkpointer = InMemorySaver()
        graph = build_lose_graph(checkpointer=checkpointer)
    run_id = thread_id or uuid4().hex
    initial = {
        "run_id": run_id,
        "as_of": as_of,
        "window_days": window_days,
        "deals": [deal.model_dump(mode="json") for deal in deals],
        "writeback_enabled": (
            settings.crm_writeback_enabled if writeback_enabled is None else writeback_enabled
        ),
        "dry_run": dry_run,
        "emit_stdout": emit_stdout,
        "database_url": database_url or settings.database_url,
        "errors": [],
    }
    config = {
        "configurable": {
            "thread_id": run_id,
            "crm": crm,
            "extractor": extractor,
        }
    }
    result = graph.invoke(initial, config)
    return _public_result(result, thread_id=run_id)


def resume_lose_bot(*, graph, thread_id: str, approved: bool, crm=None) -> dict:
    config = {"configurable": {"thread_id": thread_id, "crm": crm}}
    result = graph.invoke(Command(resume={"approved": approved}), config)
    return _public_result(result, thread_id=thread_id)


def _interrupts(result: dict) -> list[dict]:
    payloads = []
    for item in result.get("__interrupt__") or []:
        payloads.append({"id": getattr(item, "id", None), "value": getattr(item, "value", None)})
    return payloads


def _public_result(result: dict, *, thread_id: str) -> dict:
    interrupts = _interrupts(result)
    status = result.get("writeback_status")
    if interrupts:
        status = "pending_approval"
    return {
        "run_id": result.get("run_id") or thread_id,
        "thread_id": thread_id,
        "extractor": result.get("extractor_name"),
        "period": {
            "start": result.get("period_start"),
            "end": result.get("period_end"),
        },
        "digest_text": result.get("digest_text") or "",
        "slack": {
            "text": result.get("slack_text") or "",
            "blocks": result.get("slack_blocks") or [],
        },
        "clusters": result.get("clusters") or {},
        "signals_written": result.get("signals_written") or 0,
        "writeback_status": status or "disabled",
        "interrupts": interrupts,
        "errors": result.get("errors") or [],
        "delivery_status": result.get("delivery_status"),
    }
