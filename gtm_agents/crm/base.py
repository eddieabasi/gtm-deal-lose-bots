"""The CRM surface both bots use. Adapters hide vendor payloads."""

from typing import Protocol

from gtm_agents.domain import Deal


class CRMAdapter(Protocol):
    """Read closed deals and, only when write-back is enabled, update properties."""

    name: str

    def list_closed_deals(
        self, *, since: str | None = None, until: str | None = None
    ) -> list[Deal]:
        """Return won and lost deals whose close date falls in the window, inclusive."""

    def get_deal(self, deal_id: str) -> Deal | None:
        """Return one deal, or None when the adapter does not have it."""

    def update_deal_properties(self, deal_id: str, properties: dict[str, str]) -> None:
        """Write properties. Implementations must refuse when writes are disabled."""
