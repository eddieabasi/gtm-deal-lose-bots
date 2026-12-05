"""ChatXAI factory. Tests mock `build_chat_model` and never call xAI."""

from langchain_xai import ChatXAI

from gtm_agents.config import Settings
from gtm_agents.errors import ConfigurationError


def build_chat_model(settings: Settings) -> ChatXAI:
    """Build a Grok chat model. Reasoning effort is optional and model-specific."""
    if not settings.xai_api_key:
        raise ConfigurationError("XAI_API_KEY is required to call ChatXAI.")
    kwargs: dict = {
        "model": settings.xai_model,
        "temperature": 0,
        "api_key": settings.xai_api_key,
        "max_retries": 2,
        "timeout": 90,
    }
    if settings.xai_reasoning_effort:
        # langchain-xai >= 1.3 moves this into extra_body for the xAI API.
        kwargs["extra_body"] = {"reasoning_effort": settings.xai_reasoning_effort}
    return ChatXAI(**kwargs)
