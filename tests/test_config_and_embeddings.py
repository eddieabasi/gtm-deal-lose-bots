import math

import httpx
import pytest

from gtm_agents.config import CHEAPER_MODEL, DEFAULT_MODEL, Settings
from gtm_agents.embeddings import HashEmbeddings, OpenAIEmbeddings, build_embeddings, cosine
from gtm_agents.errors import ConfigurationError


def test_default_model_ids():
    settings = Settings()
    assert settings.xai_model == DEFAULT_MODEL == "grok-4.7"
    assert CHEAPER_MODEL == "grok-4.3"
    assert settings.crm_writeback_enabled is False
    assert settings.slack_dry_run is True
    assert settings.embedding_provider == "hash"
    assert settings.xai_api_key is None


def test_blank_secret_is_missing(monkeypatch):
    monkeypatch.setenv("XAI_API_KEY", "  ")
    assert Settings().xai_api_key is None


def test_reasoning_effort_is_model_specific(monkeypatch):
    monkeypatch.setenv("XAI_MODEL", "grok-4.7")
    monkeypatch.setenv("XAI_REASONING_EFFORT", "none")
    with pytest.raises(ValueError, match="grok-4.7"):
        Settings()
    monkeypatch.setenv("XAI_MODEL", "grok-4.3")
    monkeypatch.setenv("XAI_REASONING_EFFORT", "none")
    assert Settings().xai_reasoning_effort == "none"


def test_hash_embeddings_are_deterministic_and_normalized():
    embedder = HashEmbeddings(32)
    first = embedder.embed_query("price objection on the enterprise deal")
    second = embedder.embed_query("price objection on the enterprise deal")
    other = embedder.embed_query("zebra quilt museum hours")
    assert first == second
    assert len(first) == 32
    assert math.isclose(math.sqrt(sum(value * value for value in first)), 1.0, rel_tol=1e-6)
    related = embedder.embed_query("price objection")
    assert cosine(first, related) > cosine(first, other)


def test_openai_embeddings_preserve_order():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer test-key"
        body = request.read()
        assert b"text-embedding-3-small" in body
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 1, "embedding": [0.0, 3.0]},
                    {"index": 0, "embedding": [3.0, 0.0]},
                ]
            },
        )

    client = httpx.Client(
        base_url="https://example.test/v1", transport=httpx.MockTransport(handler)
    )
    embedder = OpenAIEmbeddings(
        api_key="test-key",
        model="text-embedding-3-small",
        dimensions=2,
        client=client,
    )
    vectors = embedder.embed_documents(["left", "right"])
    assert vectors[0] == [1.0, 0.0]
    assert vectors[1] == [0.0, 1.0]


def test_unknown_embedding_provider_is_rejected():
    settings = Settings(embedding_provider="hash")
    assert isinstance(build_embeddings(settings), HashEmbeddings)
    with pytest.raises(ConfigurationError):
        build_embeddings(Settings(embedding_provider="openai"))
