"""FastAPI app: health, HubSpot webhook, and manual agent triggers."""

from gtm_agents.api.app import app, create_app

__all__ = ["app", "create_app"]
