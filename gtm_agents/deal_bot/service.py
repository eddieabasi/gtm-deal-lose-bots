"""Run the Deal bot stub against the shared risk-signal store."""

from gtm_agents.config import get_settings
from gtm_agents.deal_bot.graph import build_deal_graph, public_deal_result
from gtm_agents.domain import Deal
from gtm_agents.tracing import apply_tracing


def run_deal_bot(
    deal: Deal,
    *,
    database_url: str | None = None,
    as_of: str | None = None,
    crm=None,
    graph=None,
) -> dict:
    settings = get_settings()
    apply_tracing(settings)
    if graph is None:
        graph = build_deal_graph()
    state = {
        "deal_id": deal.id,
        "deal": deal.model_dump(mode="json"),
        "database_url": database_url or settings.database_url,
        "as_of": as_of or settings.sample_as_of,
        "stall_days": settings.deal_stall_days,
        "errors": [],
    }
    result = graph.invoke(state, {"configurable": {"thread_id": deal.id, "crm": crm}})
    return public_deal_result(result)
