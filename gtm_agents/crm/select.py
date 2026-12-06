"""Choose the CRM. A HubSpot token means the live portal. Otherwise the JSON file."""

from gtm_agents.config import Settings
from gtm_agents.crm.hubspot import HubSpotCRM
from gtm_agents.crm.memory import MemoryCRM
from gtm_agents.domain import Deal
from gtm_agents.errors import ConfigurationError


def crm_backend(settings: Settings, source: str = "auto") -> str:
    """`auto` uses HubSpot when HUBSPOT_TOKEN is set, and the file otherwise."""
    if source not in {"auto", "file", "hubspot"}:
        raise ConfigurationError("CRM source must be auto, file, or hubspot.")
    if source == "file":
        return "file"
    if source == "hubspot" or settings.hubspot_token:
        if not settings.hubspot_token:
            raise ConfigurationError("HUBSPOT_TOKEN is required to read the HubSpot portal.")
        return "hubspot"
    return "file"


def open_crm(
    settings: Settings,
    deals: list[Deal] | None = None,
    *,
    source: str = "auto",
):
    """Open the adapter for this process. Caller closes a HubSpot client if it has close()."""
    if crm_backend(settings, source) == "hubspot":
        return HubSpotCRM(
            token=settings.hubspot_token or "",
            writes_enabled=settings.crm_writeback_enabled,
            closed_won_stages=settings.closed_won_stages(),
            closed_lost_stages=settings.closed_lost_stages(),
            base_url=settings.hubspot_base_url,
            segment_property=settings.hubspot_segment_property,
            industry_property=settings.hubspot_industry_property,
            competitor_property=settings.hubspot_competitor_property,
            stage_lost_property=settings.hubspot_stage_lost_property,
        )
    return MemoryCRM(list(deals or []), writes_enabled=settings.crm_writeback_enabled)
