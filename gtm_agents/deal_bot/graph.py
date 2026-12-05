"""Deal bot graph.

Week 1 implements load_deal and retrieve_risk_signals. The other nodes are the
week-2 shape: deal risk, stalled-deal detection, MEDDICC gaps, missing
stakeholders, and next-best-action. They record that they are not implemented
and they do not invent scores.
"""

from langgraph.graph import END, START, StateGraph

from gtm_agents.config import get_settings
from gtm_agents.deal_bot.state import MEDDICC_ELEMENTS, STAKEHOLDER_ROLES, DealBotState
from gtm_agents.embeddings import build_embeddings
from gtm_agents.memory.store import RiskSignalStore

IMPLEMENTED = {
    "load_deal": True,
    "retrieve_risk_signals": True,
    "score_deal_risk": False,
    "detect_stalled_deal": False,
    "review_meddicc": False,
    "find_missing_stakeholders": False,
    "next_best_action": False,
}


def _stub(node_name: str):
    def node(state: DealBotState) -> dict:
        return {"stub_log": [f"week-2: {node_name} is not implemented"], "status": "stub"}

    return node


def load_deal(state: DealBotState, config) -> dict:
    if state.get("deal"):
        return {"status": "stub", "deal_id": state.get("deal_id") or state["deal"].get("id")}
    crm = ((config or {}).get("configurable") or {}).get("crm")
    deal_id = state.get("deal_id")
    if crm is not None and deal_id:
        deal = crm.get_deal(deal_id)
        if deal is not None:
            payload = deal.model_dump(mode="json")
            return {"deal": payload, "deal_id": deal.id, "status": "stub"}
    return {
        "status": "stub",
        "deal": None,
        "stub_log": ["load_deal: deal not found"],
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
        return {"retrieved_signals": [], "status": "stub"}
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
        return {"retrieved_signals": [], "status": "stub", "errors": errors}
    finally:
        if store is not None:
            store.close()
    return {"retrieved_signals": signals, "status": "stub"}


def build_deal_graph(checkpointer=None):
    builder = StateGraph(DealBotState)
    builder.add_node("load_deal", load_deal)
    builder.add_node("retrieve_risk_signals", retrieve_risk_signals)
    builder.add_node("score_deal_risk", _stub("score_deal_risk"))
    builder.add_node("detect_stalled_deal", _stub("detect_stalled_deal"))
    builder.add_node("review_meddicc", _stub("review_meddicc"))
    builder.add_node("find_missing_stakeholders", _stub("find_missing_stakeholders"))
    builder.add_node("next_best_action", _stub("next_best_action"))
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
    """API and CLI view. Null scores mean the week-2 nodes have not run."""
    return {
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
