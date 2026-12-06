"""CRM adapters. HubSpot is first. Salesforce can implement the same protocol later."""

from gtm_agents.crm.base import CRMAdapter
from gtm_agents.crm.hubspot import HubSpotCRM
from gtm_agents.crm.memory import MemoryCRM
from gtm_agents.crm.select import crm_backend, open_crm

__all__ = ["CRMAdapter", "HubSpotCRM", "MemoryCRM", "crm_backend", "open_crm"]
