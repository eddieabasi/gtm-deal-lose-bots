"""Slack delivery. Dry-run prints Block Kit and never needs a token."""

from gtm_agents.slack.delivery import deliver_message

__all__ = ["deliver_message"]
