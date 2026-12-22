"""Embedding provider selection and the OpenAI request path.

The suite runs with EMBEDDING_PROVIDER=local (see conftest), so these tests
drive the OpenAI provider through an injected httpx transport rather than the
network. What is being checked is the part that silently ruins retrieval when
it is wrong: that the caller gets one vector per input, in the order it asked
for them.
"""

from __future__ import annotations

import json
import secrets

import httpx
import pytest

from app.core.config import reset_settings_cache
from app.rag.embeddings.service import (
    EmbeddingError,
    EmbeddingService,
    LocalHashEmbeddingProvider,
    OpenAIEmbeddingProvider,
    build_embedding_provider,
)


def _provider(handler, **kwargs) -> OpenAIEmbeddingProvider:
    return OpenAIEmbeddingProvider(
        model="text-embedding-3-small",
        dimension=4,
        api_key="sk-test",
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


# ---------------------------------------------------------------------------
# Provider selection
# ---------------------------------------------------------------------------


def test_auto_selects_openai_when_key_present(monkeypatch):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "auto")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    reset_settings_cache()
    try:
        assert isinstance(build_embedding_provider(), OpenAIEmbeddingProvider)
    finally:
        reset_settings_cache()


def test_auto_falls_back_to_local_without_key(monkeypatch, tmp_path):
    monkeypatch.setenv("MINILM_DIR", str(tmp_path))  # no local model installed
    monkeypatch.setenv("EMBEDDING_PROVIDER", "auto")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    reset_settings_cache()
    try:
        provider = build_embedding_provider()
        assert isinstance(provider, LocalHashEmbeddingProvider)
        # Hash vectors must not be recorded under the OpenAI model name, or a
        # later reindex cannot tell real embeddings from placeholders.
        assert provider.model == "local-hash-embedding-v1"
    finally:
        reset_settings_cache()


def test_auto_uses_the_local_model_when_it_is_installed(monkeypatch, tmp_path):
    (tmp_path / "model_quantized.onnx").write_bytes(b"placeholder")
    loaded = []
    monkeypatch.setattr("app.rag.embeddings.minilm.load_model", loaded.append)
    monkeypatch.setenv("MINILM_DIR", str(tmp_path))
    monkeypatch.setenv("EMBEDDING_PROVIDER", "auto")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    reset_settings_cache()
    try:
        build_embedding_provider()
        assert loaded == [str(tmp_path)]
    finally:
        reset_settings_cache()


def test_auto_fails_loudly_without_key_in_production(monkeypatch, tmp_path):
    monkeypatch.setenv("MINILM_DIR", str(tmp_path))  # no local model installed
    """The one env where a silent, wrong-answer fallback is unacceptable."""
    monkeypatch.setenv("ENV", "production")
    # A deployed ENV refuses published JWT secrets, conftest\'s included.
    monkeypatch.setenv("JWT_SECRET", secrets.token_urlsafe(48))
    monkeypatch.setenv("EMBEDDING_PROVIDER", "auto")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    reset_settings_cache()
    try:
        with pytest.raises(EmbeddingError, match="non-semantic"):
            build_embedding_provider()
    finally:
        monkeypatch.delenv("ENV", raising=False)
        reset_settings_cache()


def test_auto_fails_loudly_without_key_in_staging(monkeypatch, tmp_path):
    monkeypatch.setenv("MINILM_DIR", str(tmp_path))  # no local model installed
    monkeypatch.setenv("ENV", "staging")
    # A deployed ENV refuses published JWT secrets, conftest\'s included.
    monkeypatch.setenv("JWT_SECRET", secrets.token_urlsafe(48))
    monkeypatch.setenv("EMBEDDING_PROVIDER", "auto")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    reset_settings_cache()
    try:
        with pytest.raises(EmbeddingError, match="non-semantic"):
            build_embedding_provider()
    finally:
        monkeypatch.delenv("ENV", raising=False)
        reset_settings_cache()


def test_explicit_local_provider_is_still_honoured_in_production(monkeypatch):
    """The failure above is about *silent* auto-degrade, not about the local
    provider existing at all — a deliberate keyword-only deployment must
    still be possible."""
    monkeypatch.setenv("ENV", "production")
    # A deployed ENV refuses published JWT secrets, conftest\'s included.
    monkeypatch.setenv("JWT_SECRET", secrets.token_urlsafe(48))
    monkeypatch.setenv("EMBEDDING_PROVIDER", "local")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    reset_settings_cache()
    try:
        assert isinstance(build_embedding_provider(), LocalHashEmbeddingProvider)
    finally:
        monkeypatch.delenv("ENV", raising=False)
        reset_settings_cache()


def test_explicit_openai_without_key_fails_loudly(monkeypatch):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    reset_settings_cache()
    try:
        with pytest.raises(EmbeddingError, match="OPENAI_API_KEY"):
            build_embedding_provider()
    finally:
        reset_settings_cache()


def test_unknown_provider_rejected(monkeypatch):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "pinecone")
    reset_settings_cache()
    try:
        with pytest.raises(EmbeddingError, match="Unknown embedding provider"):
            build_embedding_provider()
    finally:
        reset_settings_cache()


# ---------------------------------------------------------------------------
# OpenAI request path
# ---------------------------------------------------------------------------


async def test_requests_configured_dimensions():
    """The vector(384) column and its HNSW index depend on this parameter."""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.5, 0.5, 0.5, 0.5]}]})

    await _provider(handler).embed(["hello"])
    assert seen["dimensions"] == 4
    assert seen["model"] == "text-embedding-3-small"


async def test_results_realigned_to_input_order():
    """OpenAI may return items out of order; position carries the identity."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 2, "embedding": [0.0, 0.0, 0.0, 1.0]},
                    {"index": 0, "embedding": [1.0, 0.0, 0.0, 0.0]},
                    {"index": 1, "embedding": [0.0, 1.0, 0.0, 0.0]},
                ]
            },
        )

    vectors = await _provider(handler).embed(["a", "b", "c"])
    assert vectors[0] == [1.0, 0.0, 0.0, 0.0]
    assert vectors[1] == [0.0, 1.0, 0.0, 0.0]
    assert vectors[2] == [0.0, 0.0, 0.0, 1.0]


async def test_blank_input_substituted_not_dropped():
    """Empty strings are rejected by the API; alignment must survive them."""
    sent: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 0, "embedding": [1.0, 0.0, 0.0, 0.0]},
                    {"index": 1, "embedding": [0.0, 1.0, 0.0, 0.0]},
                ]
            },
        )

    vectors = await _provider(handler).embed(["real text", "   "])
    assert sent["input"] == ["real text", " "]
    assert len(vectors) == 2


async def test_count_mismatch_is_an_error():
    """Silently returning fewer vectors would misalign every downstream row."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0, 0, 0, 0]}]})

    with pytest.raises(EmbeddingError, match="1 embeddings for 2 inputs"):
        await _provider(handler).embed(["a", "b"])


async def test_batches_large_inputs():
    """Batching must not change the number or order of returned vectors."""
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        batch = json.loads(request.content)["input"]
        calls.append(len(batch))
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": i, "embedding": [float(i), 0.0, 0.0, 0.0]} for i in range(len(batch))
                ]
            },
        )

    vectors = await _provider(handler).embed([f"chunk {i}" for i in range(300)])
    assert len(vectors) == 300
    assert calls == [128, 128, 44]


async def test_retries_transient_failure():
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] < 3:
            return httpx.Response(503, text="upstream unavailable")
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0, 0, 0, 0]}]})

    vectors = await _provider(handler).embed(["hello"])
    assert attempts["n"] == 3
    assert vectors == [[1.0, 0.0, 0.0, 0.0]]


async def test_does_not_retry_bad_request():
    """A 400 is our bug — resending it just burns the rate limit."""
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        return httpx.Response(400, text="invalid dimensions")

    with pytest.raises(EmbeddingError, match="rejected the request"):
        await _provider(handler).embed(["hello"])
    assert attempts["n"] == 1


async def test_gives_up_after_max_attempts():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    with pytest.raises(EmbeddingError, match="failed after 3 attempts"):
        await _provider(handler).embed(["hello"])


# ---------------------------------------------------------------------------
# Service integration
# ---------------------------------------------------------------------------


async def test_service_reports_provider_identity():
    """Stored rows record model + dimension from here; they must be truthful."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0, 0, 0, 0]}]})

    service = EmbeddingService(provider=_provider(handler))
    assert service.model == "text-embedding-3-small"
    assert service.dimension == 4
    assert await service.embed_query("hello") == [1.0, 0.0, 0.0, 0.0]


async def test_empty_batch_makes_no_request():
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("should not issue a request for an empty batch")

    assert await _provider(handler).embed([]) == []


async def test_batch_survives_eviction_and_preserves_duplicates():
    service = EmbeddingService(cache_size=1)
    texts = ["solar", "wind", "solar", "water"]
    expected = [await service.embed_query(text) for text in texts]
    assert await service.embed_queries(texts) == expected
