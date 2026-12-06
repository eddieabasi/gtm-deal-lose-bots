"""Runtime settings. Every secret is read from the environment."""

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Checked on 2026-12-05 against
# https://docs.x.ai/developers/model-capabilities/text/reasoning
# (page last updated 2026-11-25). grok-4.7 is the default. grok-4.3 is the
# cheaper option and the only one of the two that accepts reasoning effort "none".
DEFAULT_MODEL = "grok-4.7"
CHEAPER_MODEL = "grok-4.3"

# Effort levels published for the current Grok chat models on that same page.
REASONING_EFFORTS: dict[str, frozenset[str]] = {
    "grok-4.7": frozenset({"low", "medium", "high", "xhigh"}),
    "grok-4.6": frozenset({"low", "medium", "high", "xhigh"}),
    "grok-4.5": frozenset({"low", "medium", "high"}),
    "grok-4.3": frozenset({"none", "low", "medium"}),
}


def _blank_to_none(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


class Settings(BaseSettings):
    """Environment-backed settings. Missing `.env` is fine."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    xai_api_key: str | None = None
    xai_model: str = DEFAULT_MODEL
    xai_reasoning_effort: str | None = None
    gtm_extractor: str = "auto"

    embedding_provider: str = "hash"
    embedding_dimensions: int = 64
    openai_api_key: str | None = None
    openai_embedding_model: str = "text-embedding-3-small"
    openai_base_url: str = "https://api.openai.com/v1"
    gemini_api_key: str | None = None
    gemini_embedding_model: str = "gemini-embedding-2"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"

    database_url: str = "sqlite:///./data/gtm.db"

    slack_bot_token: str | None = None
    slack_app_token: str | None = None
    slack_channel_id: str | None = None
    slack_dry_run: bool = True

    hubspot_token: str | None = None
    hubspot_client_secret: str | None = None
    hubspot_base_url: str = "https://api.hubapi.com"
    hubspot_closed_won_stages: str = "closedwon"
    hubspot_closed_lost_stages: str = "closedlost"
    hubspot_segment_property: str = "segment"
    hubspot_industry_property: str = "industry"
    hubspot_competitor_property: str = "competitor"
    hubspot_stage_lost_property: str = "stage_lost"

    crm_writeback_enabled: bool = False
    deal_stall_days: int = 14
    # Empty keeps the in-process saver. A path keeps a paused write across restarts.
    checkpoint_path: str | None = None

    langsmith_api_key: str | None = None
    langsmith_tracing: bool = False
    langsmith_project: str = "gtm-lose-deal-bots"

    sample_as_of: str = "2026-12-05"

    @field_validator(
        "xai_api_key",
        "xai_reasoning_effort",
        "openai_api_key",
        "gemini_api_key",
        "slack_bot_token",
        "slack_app_token",
        "slack_channel_id",
        "hubspot_token",
        "hubspot_client_secret",
        "langsmith_api_key",
        "checkpoint_path",
        mode="before",
    )
    @classmethod
    def blank_is_missing(cls, value: str | None) -> str | None:
        if isinstance(value, str) or value is None:
            return _blank_to_none(value)
        return value

    @field_validator("xai_model", "gtm_extractor", "embedding_provider")
    @classmethod
    def strip_lower(cls, value: str) -> str:
        return value.strip()

    @field_validator("gtm_extractor")
    @classmethod
    def known_extractor(cls, value: str) -> str:
        allowed = {"auto", "llm", "heuristic"}
        if value not in allowed:
            raise ValueError(f"GTM_EXTRACTOR must be one of {sorted(allowed)}.")
        return value

    @field_validator("embedding_provider")
    @classmethod
    def known_embedding_provider(cls, value: str) -> str:
        lowered = value.lower()
        if lowered not in {"hash", "openai", "gemini"}:
            raise ValueError("EMBEDDING_PROVIDER must be 'hash', 'openai', or 'gemini'.")
        return lowered

    @field_validator("embedding_dimensions")
    @classmethod
    def dimension_bounds(cls, value: int) -> int:
        if not 8 <= value <= 4096:
            raise ValueError("EMBEDDING_DIMENSIONS must be between 8 and 4096.")
        return value

    @model_validator(mode="after")
    def reasoning_effort_matches_model(self) -> "Settings":
        effort = self.xai_reasoning_effort
        if effort is None:
            return self
        allowed = REASONING_EFFORTS.get(self.xai_model)
        if allowed is not None and effort not in allowed:
            choices = ", ".join(sorted(allowed))
            raise ValueError(
                f"XAI_REASONING_EFFORT={effort!r} is not valid for {self.xai_model}. "
                f"Valid values: {choices}."
            )
        return self

    def closed_won_stages(self) -> list[str]:
        return _split_csv(self.hubspot_closed_won_stages)

    def closed_lost_stages(self) -> list[str]:
        return _split_csv(self.hubspot_closed_lost_stages)


def _split_csv(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def get_settings() -> Settings:
    """Read settings from the environment. Callers that change env should call again."""
    return Settings()
