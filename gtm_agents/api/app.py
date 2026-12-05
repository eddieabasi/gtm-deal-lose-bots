"""HTTP surface for the week-1 agents.

The HubSpot webhook only acknowledges closed-lost events. It does not write
back to the CRM. Manual run endpoints execute the bots against a Deal list the
caller supplies, or against a synthetic JSON file on disk.
"""

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel

from gtm_agents.config import get_settings
from gtm_agents.crm.memory import MemoryCRM
from gtm_agents.deal_bot.graph import build_deal_graph
from gtm_agents.deal_bot.service import run_deal_bot
from gtm_agents.domain import Deal
from gtm_agents.lose_bot.graph import build_lose_graph
from gtm_agents.lose_bot.service import resume_lose_bot, run_lose_bot
from gtm_agents.synthetic.generator import load_deals


class LoseRunRequest(BaseModel):
    deals: list[dict] | None = None
    input_path: str | None = None
    as_of: str = "2026-12-05"
    window_days: int = 7
    database_url: str | None = None


class ResumeRequest(BaseModel):
    thread_id: str
    approved: bool = False


class DealRunRequest(BaseModel):
    deal: dict | None = None
    deal_id: str | None = None
    input_path: str | None = None
    database_url: str | None = None


def parse_hubspot_events(payload: object, *, closed_lost_stages: list[str]) -> dict:
    """Pull closed-lost deal ids out of a HubSpot webhook body."""
    if isinstance(payload, dict) and "events" in payload:
        events = payload["events"]
    elif isinstance(payload, list):
        events = payload
    else:
        raise ValueError("HubSpot webhook body must be a list of events or {'events': [...]}.")
    if not isinstance(events, list):
        raise ValueError("HubSpot events must be a list.")
    closed_lost: list[str] = []
    ignored = 0
    for event in events:
        if not isinstance(event, dict):
            ignored += 1
            continue
        property_name = event.get("propertyName")
        property_value = str(event.get("propertyValue") or "")
        if property_name == "dealstage" and property_value in closed_lost_stages:
            closed_lost.append(str(event.get("objectId")))
        else:
            ignored += 1
    return {"accepted": len(events), "closed_lost": closed_lost, "ignored": ignored}


def _database_url(requested: str | None) -> str | None:
    """Allow sqlite overrides from a request. Do not retarget a server database."""
    if requested is None:
        return None
    if requested.startswith("sqlite:"):
        return requested
    raise HTTPException(
        status_code=400,
        detail="This endpoint only accepts a sqlite database_url override.",
    )


def _load_request_deals(deals: list[dict] | None, input_path: str | None) -> list[Deal]:
    if deals is not None:
        return [Deal.model_validate(item) for item in deals]
    if input_path:
        path = Path(input_path)
        if not path.exists():
            raise HTTPException(status_code=400, detail=f"Input file not found: {input_path}")
        return load_deals(path)
    raise HTTPException(status_code=400, detail="Provide deals or input_path.")


def create_app() -> FastAPI:
    app = FastAPI(
        title="GTM Lose and Deal bots",
        version="0.1.0",
        summary="Week-1 win-loss analyst and a stubbed live-deal copilot.",
    )
    app.state.checkpointer = InMemorySaver()
    app.state.lose_graph = build_lose_graph(checkpointer=app.state.checkpointer)
    app.state.deal_graph = build_deal_graph()
    app.state.pending = {}

    @app.get("/")
    def root() -> dict:
        return {
            "service": "gtm-lose-deal-bots",
            "health": "/health",
            "docs": "/docs",
        }

    @app.get("/health")
    def health() -> dict:
        settings = get_settings()
        return {
            "ok": True,
            "model": settings.xai_model,
            "extractor": settings.gtm_extractor,
            "crm_writeback_enabled": settings.crm_writeback_enabled,
            "slack_dry_run": settings.slack_dry_run,
        }

    @app.post("/v1/webhooks/hubspot")
    async def hubspot_webhook(request: Request) -> dict:
        settings = get_settings()
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Webhook body must be JSON.") from exc
        try:
            parsed = parse_hubspot_events(payload, closed_lost_stages=settings.closed_lost_stages())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return parsed

    @app.post("/v1/lose-bot/runs")
    def run_lose(body: LoseRunRequest, request: Request) -> dict:
        settings = get_settings()
        deals = _load_request_deals(body.deals, body.input_path)
        crm = MemoryCRM(deals, writes_enabled=settings.crm_writeback_enabled)
        outcome = run_lose_bot(
            deals,
            settings=settings,
            as_of=body.as_of,
            window_days=body.window_days,
            dry_run=True,
            emit_stdout=False,
            database_url=_database_url(body.database_url),
            crm=crm,
            graph=request.app.state.lose_graph,
        )
        if outcome["interrupts"]:
            request.app.state.pending[outcome["thread_id"]] = crm
        return outcome

    @app.post("/v1/lose-bot/resume")
    def resume(body: ResumeRequest, request: Request) -> dict:
        settings = get_settings()
        if not settings.crm_writeback_enabled:
            raise HTTPException(status_code=409, detail="CRM write-back is disabled.")
        crm = request.app.state.pending.get(body.thread_id)
        if crm is None:
            raise HTTPException(status_code=404, detail="No paused run for that thread.")
        outcome = resume_lose_bot(
            graph=request.app.state.lose_graph,
            thread_id=body.thread_id,
            approved=body.approved,
            crm=crm,
        )
        if not outcome["interrupts"]:
            request.app.state.pending.pop(body.thread_id, None)
        return outcome

    @app.post("/v1/deal-bot/runs")
    def run_deal(body: DealRunRequest, request: Request) -> dict:
        deals = _load_request_deals(
            [body.deal] if body.deal is not None else None,
            None if body.deal is not None else body.input_path,
        )
        if body.deal is None:
            if not body.deal_id:
                raise HTTPException(status_code=400, detail="Provide deal or deal_id.")
            match = next((deal for deal in deals if deal.id == body.deal_id), None)
            if match is None:
                raise HTTPException(status_code=404, detail=f"No deal {body.deal_id}.")
            deal = match
        else:
            deal = deals[0]
        return run_deal_bot(
            deal,
            database_url=_database_url(body.database_url),
            graph=request.app.state.deal_graph,
        )

    return app


app = create_app()
