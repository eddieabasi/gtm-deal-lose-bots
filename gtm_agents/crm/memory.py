"""In-memory CRM backed by synthetic deals or any other Deal list."""

from gtm_agents.domain import Deal
from gtm_agents.errors import CRMWriteDisabled


class MemoryCRM:
    """A CRM adapter that never leaves the process. Used for the public sample."""

    name = "memory"

    def __init__(self, deals: list[Deal], *, writes_enabled: bool = False) -> None:
        self._deals = {deal.id: deal for deal in deals}
        self.writes_enabled = writes_enabled
        self.updates: list[tuple[str, dict[str, str]]] = []

    def list_closed_deals(
        self, *, since: str | None = None, until: str | None = None
    ) -> list[Deal]:
        selected: list[Deal] = []
        for deal in self._deals.values():
            if deal.outcome not in {"won", "lost"}:
                continue
            if since and deal.close_date < since:
                continue
            if until and deal.close_date > until:
                continue
            selected.append(deal)
        return sorted(selected, key=lambda deal: (deal.close_date, deal.id))

    def get_deal(self, deal_id: str) -> Deal | None:
        return self._deals.get(deal_id)

    def update_deal_properties(self, deal_id: str, properties: dict[str, str]) -> None:
        if not self.writes_enabled:
            raise CRMWriteDisabled("CRM write-back is disabled.")
        if deal_id not in self._deals:
            raise KeyError(deal_id)
        self.updates.append((deal_id, dict(properties)))
