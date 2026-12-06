"""Embeddings providers.

xAI's published chat catalog (checked 2026-12-05) lists grok-4.7 and grok-4.3 and
does not list a standalone embeddings model that returns vectors for arbitrary text.
Collections can index documents with grok-embedding-small, and that index stays
inside xAI. This module therefore keeps the provider configurable. The default is
a local hashing embedder so the repo runs with no extra key.
"""

import hashlib
import math
import re
from typing import Protocol

import httpx

from gtm_agents.config import Settings
from gtm_agents.errors import ConfigurationError


class EmbeddingsProvider(Protocol):
    dimensions: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Return one L2-normalized vector per input text."""

    def embed_query(self, text: str) -> list[float]:
        """Return one L2-normalized vector."""


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0:
        return vector
    return [value / norm for value in vector]


class HashEmbeddings:
    """Deterministic token-hashing embedder. Same text, same vector, no network."""

    def __init__(self, dimensions: int = 64) -> None:
        self.dimensions = dimensions

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        tokens = re.findall(r"[a-z0-9]+", text.lower())
        for token in tokens:
            digest = hashlib.sha256(token.encode()).digest()
            bucket = int.from_bytes(digest[:4], "little") % self.dimensions
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vector[bucket] += sign
        return _normalize(vector)


class OpenAIEmbeddings:
    """OpenAI embeddings over HTTP. Used only when EMBEDDING_PROVIDER=openai."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        dimensions: int,
        base_url: str = "https://api.openai.com/v1",
        client: httpx.Client | None = None,
    ) -> None:
        self.dimensions = dimensions
        self._model = model
        self._api_key = api_key
        self._client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=30.0)
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        response = self._client.post(
            "/embeddings",
            headers={"Authorization": f"Bearer {self._api_key}"},
            json={"model": self._model, "input": texts, "dimensions": self.dimensions},
        )
        response.raise_for_status()
        rows = sorted(response.json()["data"], key=lambda item: item["index"])
        vectors = [_normalize(list(row["embedding"])) for row in rows]
        for vector in vectors:
            if len(vector) != self.dimensions:
                raise ConfigurationError(
                    "The embeddings API returned a vector with "
                    f"{len(vector)} dimensions, expected {self.dimensions}."
                )
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


class GeminiEmbeddings:
    """Gemini text embeddings. Documents and queries use different task prefixes.

    gemini-embedding-2 (checked 2026-12-06) accepts 128 to 3072 dimensions and
    recommends 768. Truncated vectors are normalized again here. The key stays
    in the x-goog-api-key header and is stripped from errors.
    """

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-embedding-2",
        dimensions: int = 768,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        client: httpx.Client | None = None,
    ) -> None:
        self.dimensions = dimensions
        self._model = model
        self._api_key = api_key
        self._client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=30.0)
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        prepared = [f"title: none | text: {text or ' '}" for text in texts]
        return self._embed(prepared)

    def embed_query(self, text: str) -> list[float]:
        return self._embed([f"task: search result | query: {text or ' '}"])[0]

    def _embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model_name = f"models/{self._model}"
        response = self._client.post(
            f"/models/{self._model}:batchEmbedContents",
            headers={"x-goog-api-key": self._api_key},
            json={
                "requests": [
                    {
                        "model": model_name,
                        "content": {"parts": [{"text": text}]},
                        "output_dimensionality": self.dimensions,
                    }
                    for text in texts
                ]
            },
        )
        if response.status_code >= 400:
            body = response.text.replace(self._api_key, "[redacted]")[:300]
            raise ConfigurationError(
                f"Gemini embeddings failed with HTTP {response.status_code}: {body}"
            )
        rows = response.json().get("embeddings") or []
        if len(rows) != len(texts):
            raise ConfigurationError(
                f"Gemini returned {len(rows)} embeddings for {len(texts)} inputs."
            )
        vectors = [_normalize(list(row.get("values") or [])) for row in rows]
        for vector in vectors:
            if len(vector) != self.dimensions:
                raise ConfigurationError(
                    "Gemini returned a vector with "
                    f"{len(vector)} dimensions, expected {self.dimensions}."
                )
        return vectors


def build_embeddings(settings: Settings) -> EmbeddingsProvider:
    if settings.embedding_provider == "hash":
        return HashEmbeddings(settings.embedding_dimensions)
    if settings.embedding_provider == "openai":
        if not settings.openai_api_key:
            raise ConfigurationError("EMBEDDING_PROVIDER=openai requires OPENAI_API_KEY.")
        return OpenAIEmbeddings(
            api_key=settings.openai_api_key,
            model=settings.openai_embedding_model,
            dimensions=settings.embedding_dimensions,
            base_url=settings.openai_base_url,
        )
    if settings.embedding_provider == "gemini":
        if not settings.gemini_api_key:
            raise ConfigurationError("EMBEDDING_PROVIDER=gemini requires GEMINI_API_KEY.")
        if not 128 <= settings.embedding_dimensions <= 3072:
            raise ConfigurationError(
                "Gemini embeddings need EMBEDDING_DIMENSIONS between 128 and 3072. "
                "768 is the size Google recommends."
            )
        return GeminiEmbeddings(
            api_key=settings.gemini_api_key,
            model=settings.gemini_embedding_model,
            dimensions=settings.embedding_dimensions,
            base_url=settings.gemini_base_url,
        )
    raise ConfigurationError(f"Unknown EMBEDDING_PROVIDER {settings.embedding_provider!r}.")


def cosine(left: list[float], right: list[float]) -> float:
    """Cosine similarity. Vectors from this module are already normalized."""
    if not left or len(left) != len(right):
        return 0.0
    return sum(a * b for a, b in zip(left, right, strict=True))
