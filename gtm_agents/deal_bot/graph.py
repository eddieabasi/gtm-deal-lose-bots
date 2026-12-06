"""Deal bot graph.

load_deal and retrieve_risk_signals read the CRM deal and the Lose bot store.
The later nodes score that evidence with the rules in review.py. They do not
call a model and they do not invent a win probability.
"""

from langgraph.graph import END, START, StateGraph

from gtm_agents.config import get_settings
from gtm_agents.deal_bot.review import (
    detect_stall,
    meddicc_gaps,
    missing_stakeholders,
    next_action,
    score_risk,
)
from gtm_agents.deal_bot.state import MEDDICC_ELEMENTS, STAKEHOLDER_ROLES, DealBotState
from gtm_agents.embeddings import build_embeddings
from gtm_agents.memory.store import RiskSignalStore
from gtm_agents.slack.blocks import build_deal_review

IMPLEMENTED = {
    "load_deal": True,
    "retrieve_risk_signals": True,
    "score_deal_risk": True,
    "detect_stalled_deal": True,
    "review_meddicc": True,
    "find_missing_stakeholders": True,
    "next_best_action": True,
}


def load_deal(state: DealBotState, config) -> dict:
    if state.get("deal"):
        return {"status": "reviewed", "deal_id": state.get("deal_id") or state["deal"].get("id")}
    crm = ((config or {}).get("configurable") or {}).get("crm")
    deal_id = state.get("deal_id")
    if crm is not None and deal_id:
        deal = crm.get_deal(deal_id)
        if deal is not None:
            payload = deal.model_dump(mode="json")
            return {"deal": payload, "deal_id": deal.id, "status": "reviewed"}
    return {
        "status": "missing",
        "deal": None,
        "errors": ["Deal was not on the state or the CRM adapter."],
    }


def _query_text(deal: dict) -> str:
    parts = [
        deal.get("name") or "",
        deal.get("segment") or "",
        deal.get("competitor") or "",
        deal.get("stage") or "",
    ]
    for activity in deal.get("activities") or []:
        parts.append(activity.get("body") or "")
    return "\n".join(part for part in parts if part)


def retrieve_risk_signals(state: DealBotState) -> dict:
    deal = state.get("deal")
    if not deal:
        return {"retrieved_signals": [], "status": "missing"}
    settings = get_settings()
    url = state.get("database_url") or settings.database_url
    store: RiskSignalStore | None = None
    try:
        store = RiskSignalStore(url, build_embeddings(settings))
        signals = store.query(
            text_query=_query_text(deal),
            segment=deal.get("segment"),
            competitor=deal.get("competitor"),
            stage=deal.get("stage_lost") or deal.get("stage"),
            limit=5,
        )
    except Exception:
        errors = list(state.get("errors") or [])
        errors.append("risk-signal store unavailable")
        return {"retrieved_signals": [], "status": "reviewed", "errors": errors}
    finally:
        if store is not None:
            store.close()
    return {"retrieved_signals": signals, "status": "reviewed"}


def score_deal_risk(state: DealBotState) -> dict:
    if not state.get("deal"):
        return {"risk_score": None, "risk_drivers": []}
    score, drivers = score_risk(state.get("retrieved_signals") or [])
    return {"risk_score": score, "risk_drivers": drivers, "status": "reviewed"}


def detect_stalled_deal(state: DealBotState) -> dict:
    deal = state.get("deal")
    if not deal:
        return {"stalled": None, "stall_reason": None}
    settings = get_settings()
    stalled, reason = detect_stall(
        deal,
        as_of=state.get("as_of") or settings.sample_as_of,
        stall_days=int(state.get("stall_days") or settings.deal_stall_days),
    )
    return {"stalled": stalled, "stall_reason": reason}


def review_meddicc(state: DealBotState) -> dict:
    deal = state.get("deal")
    if not deal:
        return {"meddicc_gaps": []}
    return {"meddicc_gaps": meddicc_gaps(deal)}


def find_missing_stakeholders(state: DealBotState) -> dict:
    deal = state.get("deal")
    if not deal:
        return {"missing_stakeholders": []}
    return {"missing_stakeholders": missing_stakeholders(deal)}


def recommend_next_action(state: DealBotState) -> dict:
    deal = state.get("deal")
    if not deal:
        return {"next_best_action": None}
    action = next_action(
        deal,
        risk_score=state.get("risk_score"),
        risk_drivers=list(state.get("risk_drivers") or []),
        stalled=state.get("stalled"),
        stall_reason=state.get("stall_reason"),
        gaps=list(state.get("meddicc_gaps") or []),
        missing_roles=list(state.get("missing_stakeholders") or []),
    )
    return {"next_best_action": action, "status": "reviewed"}


def build_deal_graph(checkpointer=None):
    builder = StateGraph(DealBotState)
    builder.add_node("load_deal", load_deal)
    builder.add_node("retrieve_risk_signals", retrieve_risk_signals)
    builder.add_node("score_deal_risk", score_deal_risk)
    builder.add_node("detect_stalled_deal", detect_stalled_deal)
    builder.add_node("review_meddicc", review_meddicc)
    builder.add_node("find_missing_stakeholders", find_missing_stakeholders)
    builder.add_node("next_best_action", recommend_next_action)
    builder.add_edge(START, "load_deal")
    builder.add_edge("load_deal", "retrieve_risk_signals")
    builder.add_edge("retrieve_risk_signals", "score_deal_risk")
    builder.add_edge("score_deal_risk", "detect_stalled_deal")
    builder.add_edge("detect_stalled_deal", "review_meddicc")
    builder.add_edge("review_meddicc", "find_missing_stakeholders")
    builder.add_edge("find_missing_stakeholders", "next_best_action")
    builder.add_edge("next_best_action", END)
    return builder.compile(checkpointer=checkpointer)


graph = build_deal_graph()


def public_deal_result(state: dict) -> dict:
    """API and CLI view. risk_score is a similarity index, or null when no deal loaded."""
    payload = {
        "status": state.get("status") or "stub",
        "deal_id": state.get("deal_id"),
        "implemented": dict(IMPLEMENTED),
        "meddicc_elements": list(MEDDICC_ELEMENTS),
        "stakeholder_roles": list(STAKEHOLDER_ROLES),
        "retrieved_signals": state.get("retrieved_signals") or [],
        "risk_score": state.get("risk_score"),
        "risk_drivers": state.get("risk_drivers") or [],
        "stalled": state.get("stalled"),
        "stall_reason": state.get("stall_reason"),
        "meddicc_gaps": state.get("meddicc_gaps") or [],
        "missing_stakeholders": state.get("missing_stakeholders") or [],
        "next_best_action": state.get("next_best_action"),
        "stub_log": state.get("stub_log") or [],
        "errors": state.get("errors") or [],
    }
    text, blocks = build_deal_review(payload)
    payload["slack"] = {"text": text, "blocks": blocks}
    return payload
