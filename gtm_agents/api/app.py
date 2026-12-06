"""HTTP surface for the week-1 agents.

The HubSpot webhook only acknowledges closed-lost events. It does not write
back to the CRM. Manual run endpoints execute the bots against a Deal list the
caller supplies, or against a synthetic JSON file on disk.
"""

import json
import logging
import threading
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError, field_validator

from gtm_agents.checkpoints import Checkpoint
from gtm_agents.config import get_settings
from gtm_agents.crm.hubspot import hubspot_signature_is_valid
from gtm_agents.crm.memory import MemoryCRM
from gtm_agents.crm.select import crm_backend, open_crm
from gtm_agents.deal_bot.graph import build_deal_graph
from gtm_agents.deal_bot.service import run_deal_bot
from gtm_agents.domain import Deal
from gtm_agents.embeddings import HashEmbeddings
from gtm_agents.lose_bot.graph import build_lose_graph, window_bounds
from gtm_agents.lose_bot.service import deals_from_thread, resume_lose_bot, run_lose_bot
from gtm_agents.memory.store import RiskSignalStore
from gtm_agents.synthetic.generator import load_deals

logger = logging.getLogger(__name__)
MAX_DEALS = 500
MAX_WEBHOOK_BYTES = 1_000_000
MAX_WEBHOOK_EVENTS = 1_000
_unsigned_webhook_warned = False


class LoseRunRequest(BaseModel):
    deals: list[dict] | None = None
    input_path: str | None = None
    as_of: str = "2026-12-05"
    window_days: int = Field(default=7, ge=1, le=366)
    database_url: str | None = None

    @field_validator("as_of")
    @classmethod
    def as_of_is_a_date(cls, value: str) -> str:
        try:
            date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("as_of must be an ISO date.") from exc
        return value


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
    if len(events) > MAX_WEBHOOK_EVENTS:
        raise ValueError(f"HubSpot webhook accepts at most {MAX_WEBHOOK_EVENTS} events.")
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
    """A request may repeat the server URL. It may not point the store elsewhere."""
    if requested is None:
        return None
    configured = get_settings().database_url
    if requested == configured:
        return requested
    raise HTTPException(status_code=400, detail="database_url overrides are not accepted.")


def _safe_input_path(input_path: str) -> Path:
    if "\x00" in input_path or input_path.startswith("\\\\"):
        raise HTTPException(status_code=400, detail="Invalid input path.")
    path = Path(input_path)
    if path.is_absolute():
        raise HTTPException(
            status_code=400, detail="input_path must be relative to the working directory."
        )
    root = Path.cwd().resolve()
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root):
        raise HTTPException(status_code=400, detail="input_path escapes the working directory.")
    if not resolved.is_file():
        raise HTTPException(status_code=400, detail="Input file not found.")
    return resolved


def _load_request_deals(deals: list[dict] | None, input_path: str | None) -> list[Deal]:
    if deals is not None:
        if len(deals) > MAX_DEALS:
            raise HTTPException(status_code=400, detail=f"At most {MAX_DEALS} deals per request.")
        try:
            return [Deal.model_validate(item) for item in deals]
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail="Deal payload failed validation.") from exc
    if input_path:
        path = _safe_input_path(input_path)
        try:
            loaded = load_deals(path)
        except (OSError, json.JSONDecodeError, ValidationError) as exc:
            raise HTTPException(
                status_code=400, detail="Could not read deals from input_path."
            ) from exc
        if len(loaded) > MAX_DEALS:
            raise HTTPException(status_code=400, detail=f"At most {MAX_DEALS} deals per request.")
        return loaded
    raise HTTPException(status_code=400, detail="Provide deals or input_path.")


def _request_uri(request: Request) -> str:
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = (
        request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    )
    uri = f"{proto}://{host}{request.url.path}"
    if request.url.query:
        uri = f"{uri}?{request.url.query}"
    return uri


def _warn_unsigned_webhook() -> None:
    global _unsigned_webhook_warned
    if _unsigned_webhook_warned:
        return
    _unsigned_webhook_warned = True
    logger.warning(
        "HubSpot webhook is accepting unsigned requests because HUBSPOT_CLIENT_SECRET is unset."
    )


def create_app() -> FastAPI:
    app = FastAPI(
        title="GTM Lose and Deal bots",
        version="0.1.0",
        summary="Win-loss analyst and a live-deal review.",
    )
    app.state.checkpoint = Checkpoint(get_settings().checkpoint_path)
    app.state.checkpointer = app.state.checkpoint.saver
    app.state.lose_graph = build_lose_graph(checkpointer=app.state.checkpointer)
    app.state.deal_graph = build_deal_graph()
    app.state.pending = {}
    app.state.lock = threading.Lock()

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

    @app.get("/ready")
    def ready() -> dict:
        settings = get_settings()
        store: RiskSignalStore | None = None
        try:
            store = RiskSignalStore(
                settings.database_url, HashEmbeddings(settings.embedding_dimensions)
            )
            store.count()
        except Exception as exc:
            logger.warning("readiness check failed", exc_info=True)
            raise HTTPException(
                status_code=503, detail="Risk-signal store is unavailable."
            ) from exc
        finally:
            if store is not None:
                store.close()
        return {"ok": True}

    @app.post("/v1/webhooks/hubspot")
    async def hubspot_webhook(request: Request) -> dict:
        body = await request.body()
        if len(body) > MAX_WEBHOOK_BYTES:
            raise HTTPException(status_code=413, detail="Webhook body is too large.")
        settings = get_settings()
        if settings.hubspot_client_secret:
            if not hubspot_signature_is_valid(
                secret=settings.hubspot_client_secret,
                method=request.method,
                uri=_request_uri(request),
                body=body.decode("utf-8"),
                timestamp=request.headers.get("x-hubspot-request-timestamp", ""),
                signature=request.headers.get("x-hubspot-signature-v3", ""),
            ):
                raise HTTPException(status_code=401, detail="Invalid HubSpot signature.")
        else:
            _warn_unsigned_webhook()
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="Webhook body must be JSON.") from exc
        try:
            parsed = parse_hubspot_events(payload, closed_lost_stages=settings.closed_lost_stages())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return parsed

    @app.post("/v1/lose-bot/runs")
    def run_lose(body: LoseRunRequest, request: Request) -> dict:
        settings = get_settings()
        if body.deals is None and not body.input_path and crm_backend(settings) == "hubspot":
            crm = open_crm(settings, source="hubspot")
            start, end = window_bounds(body.as_of, body.window_days)
            deals = crm.list_closed_deals(since=start.isoformat(), until=end.isoformat())
        else:
            deals = _load_request_deals(body.deals, body.input_path)
            crm = MemoryCRM(deals, writes_enabled=settings.crm_writeback_enabled)
        with request.app.state.lock:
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
        with request.app.state.lock:
            crm = request.app.state.pending.get(body.thread_id)
            if crm is None and settings.hubspot_token:
                crm = open_crm(settings, source="hubspot")
            elif crm is None:
                recovered = deals_from_thread(request.app.state.lose_graph, body.thread_id)
                if not recovered:
                    raise HTTPException(status_code=404, detail="No paused run for that thread.")
                crm = MemoryCRM(recovered, writes_enabled=True)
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
