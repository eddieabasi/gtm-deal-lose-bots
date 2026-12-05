"""Optional LangSmith tracing. Off unless LANGSMITH_TRACING is set."""

import os

from gtm_agents.config import Settings


def apply_tracing(settings: Settings) -> None:
    """Push the LangSmith env flags LangChain already reads. No-op when tracing is off."""
    if settings.langsmith_tracing:
        os.environ["LANGSMITH_TRACING"] = "true"
        os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
        if settings.langsmith_api_key:
            os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key
        return
    os.environ["LANGSMITH_TRACING"] = "false"
