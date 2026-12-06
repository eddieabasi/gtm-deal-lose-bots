"""The CRM switch stays on the file unless a HubSpot token is configured."""

import pytest

from gtm_agents.config import get_settings
from gtm_agents.crm.select import crm_backend, open_crm
from gtm_agents.errors import ConfigurationError


def test_auto_stays_on_the_file_without_a_token():
    settings = get_settings()
    assert crm_backend(settings, "auto") == "file"
    crm = open_crm(settings, [])
    assert crm.name == "memory"


def test_auto_uses_hubspot_when_the_token_is_set(monkeypatch):
    monkeypatch.setenv("HUBSPOT_TOKEN", "pat-test")
    settings = get_settings()
    assert crm_backend(settings, "auto") == "hubspot"
    crm = open_crm(settings)
    try:
        assert crm.name == "hubspot"
        assert crm.writes_enabled is False
    finally:
        crm.close()


def test_file_source_ignores_a_token(monkeypatch):
    monkeypatch.setenv("HUBSPOT_TOKEN", "pat-test")
    settings = get_settings()
    assert crm_backend(settings, "file") == "file"


def test_hubspot_source_requires_a_token():
    settings = get_settings()
    with pytest.raises(ConfigurationError, match="HUBSPOT_TOKEN"):
        crm_backend(settings, "hubspot")
