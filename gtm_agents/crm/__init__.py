"""CRM adapters. HubSpot is first. Salesforce can implement the same protocol later."""

from gtm_agents.crm.base import CRMAdapter
from gtm_agents.crm.hubspot import HubSpotCRM
from gtm_agents.crm.memory import MemoryCRM

__all__ = ["CRMAdapter", "HubSpotCRM", "MemoryCRM"]
