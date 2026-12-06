import pytest


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    database = "sqlite:///" + (tmp_path / "gtm.db").resolve().as_posix()
    monkeypatch.setenv("DATABASE_URL", database)
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("CRM_WRITEBACK_ENABLED", "false")
    monkeypatch.setenv("SLACK_DRY_RUN", "true")
    monkeypatch.setenv("GTM_EXTRACTOR", "auto")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "hash")
    for name in (
        "XAI_API_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "SLACK_BOT_TOKEN",
        "SLACK_APP_TOKEN",
        "SLACK_CHANNEL_ID",
        "CHECKPOINT_PATH",
        "HUBSPOT_TOKEN",
        "HUBSPOT_CLIENT_SECRET",
        "LANGSMITH_API_KEY",
        "XAI_REASONING_EFFORT",
    ):
        # An empty value wins over .env, so a developer's token cannot leak into tests.
        monkeypatch.setenv(name, "")
    return database
