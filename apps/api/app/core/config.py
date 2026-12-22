"""Application configuration.

All settings are loaded from environment variables (or `.env`) and validated at
startup via pydantic-settings. The application fails fast on invalid config.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import (
    Field,
    PostgresDsn,
    RedisDsn,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Strongly-typed, validated application settings."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Environment ---
    env: Literal["development", "staging", "production", "test"] = "development"
    log_level: str = "INFO"
    app_name: str = "Research Platform API"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_v1_prefix: str = "/api/v1"
    # Stored as a comma-separated string so pydantic-settings never tries to
    # JSON-parse it. Use `cors_origins_list` to get the split list.
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # --- JWT / Auth ---
    jwt_secret: str = Field(min_length=32)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    password_min_length: int = 8

    # --- Postgres ---
    postgres_user: str = "research"
    postgres_password: str = "research"
    postgres_db: str = "research_platform"
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    database_url: str | None = None
    database_echo: bool = False
    database_pool_size: int = 10
    database_max_overflow: int = 20
    local_sqlite_fallback: bool = True

    # --- Redis ---
    redis_url: RedisDsn = RedisDsn.build(scheme="redis", host="redis", port=6379, path="/0")

    # --- LLM Providers ---
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    groq_api_key: str | None = None
    together_api_key: str | None = None
    default_llm_model: str = "gpt-4o-mini"
    # Optional explicit provider override
    # (openai | anthropic | groq | together | ollama | gateway).
    # When unset, the provider is inferred from the model name, then from
    # whichever single API key is configured.
    llm_provider: str | None = None
    ollama_socket: str | None = None
    # LLM_PROVIDER=gateway sends every completion to the model gateway
    # (apps/gateway), which owns queueing, health checks and fallback across
    # local backends. The model name is passed through as a gateway alias.
    gateway_url: str | None = None
    gateway_api_key: str = ""
    fallback_provider: Literal["openai", "anthropic", "groq", "together"] | None = None
    fallback_model: str | None = None
    provider_deadline_seconds: float = Field(default=65, gt=0, le=300)
    stream_replay_seconds: int = Field(default=0, ge=0, le=300)

    # --- RAG / Embeddings ---
    # auto → OpenAI when OPENAI_API_KEY is set, else the offline hash provider
    # (which has no semantic content — see rag/embeddings/service.py).
    # Force one with "openai" or "local".
    embedding_provider: str = "auto"
    minilm_dir: str = "~/.cache/nexus/minilm"
    embedding_model: str = "text-embedding-3-small"
    # Model name recorded alongside hash vectors. Distinct from
    # `embedding_model` so switching providers cannot leave rows claiming to be
    # OpenAI vectors when they are hashes — the reindex script tells them apart
    # by this name (see scripts/reindex_embeddings.py).
    embedding_local_model: str = "local-hash-embedding-v1"
    # Must match the vector(N) column width in migration 0002. text-embedding-3-*
    # are Matryoshka models, so they serve this width natively via the
    # `dimensions` request parameter — changing it requires a schema migration
    # AND a full reindex.
    embedding_dimension: int = 384
    embedding_cache_size: int = 2048
    # Where document-chunk vectors are searched. "pgvector" (default) keeps
    # everything in Postgres. "lodestone" also writes each chunk vector to a
    # lodestone_server and searches there; Postgres stays the system of record
    # and every hit is re-checked against it (see rag/vector_backend.py).
    vector_backend: Literal["pgvector", "lodestone"] = "pgvector"
    lodestone_url: str = "http://127.0.0.1:7070"
    lodestone_ef: int = 64
    # Lodestone cannot filter, so it is asked for limit * overfetch hits and the
    # owner/metadata/model filters run afterwards; the ask grows 4x until it
    # has enough survivors or reaches lodestone_max_k (the server's k cap).
    lodestone_overfetch: int = 4
    lodestone_max_k: int = 4096
    lodestone_timeout_seconds: float = 5.0
    rag_chunk_size: int = 1000
    # ~125 tokens at 4 chars/token — enough to keep list items and sentences
    # coherent across chunk boundaries.
    rag_chunk_overlap: int = 500
    # Compression: token budget for compressed document chunks in the read path.
    rag_compression_token_budget: int = 300
    # Cross-encoder reranking (optional heavyweight dependency). When disabled
    # or the package/model is unavailable, a lexical reranker is used instead.
    rag_reranker_enabled: bool = False
    rag_reranker_model: str = "BAAI/bge-reranker-large"
    # Minimum evidence to keep a retrieved chunk: below this vector similarity
    # AND with no keyword hits, a chunk is treated as noise and dropped.
    rag_min_vector_score: float = 0.15
    # Absolute relevance floor. Unlike the rank-normalised fusion score, this
    # is measured against the query itself, so it means the same thing whether
    # a search returned two candidates or two hundred. A chunk clearing no
    # floor is not the "least bad" answer — it is not an answer, and retrieval
    # returns nothing rather than handing the model irrelevant text to cite.
    rag_min_relevance: float = 0.28
    # Hard cap on document context injected into prompts (~4 chars/token).
    rag_context_token_budget: int = 600

    # --- Attribution (Phase 6) ---
    # Causal attribution runs entirely off the request path. When disabled, the
    # capture scheduler is a no-op and no attribution rows are written.
    job_workers: int = Field(default=2, ge=0, le=32)
    job_lease_seconds: int = Field(default=120, ge=5)
    job_max_attempts: int = Field(default=4, ge=1, le=10)
    job_owner_limit: int = Field(default=128, ge=1)
    attribution_enabled: bool = True
    attribution_concurrency: int = Field(default=2, ge=1)
    attribution_max_pending: int = Field(default=128, ge=1)
    # A claim scoring below this support is treated as ungrounded by the
    # retrieved set — the hallucination signal surfaced to callers.
    attribution_support_threshold: float = 0.35
    # Edges below this causal score are noise and are not persisted.
    attribution_edge_min_causal_score: float = 0.05

    # --- Shared cache (Phase 7) ---
    # Redis tier behind the in-process caches. Matters under a load balancer:
    # a per-process cache's hit rate degrades as replicas are added, since each
    # one recomputes what its siblings already have.
    cache_enabled: bool = True
    # Embeddings are deterministic for a given (model, text), so this can be
    # long. Bumping the model changes the key, so stale vectors are impossible.
    embedding_cache_ttl_seconds: int = 7 * 24 * 3600

    # --- Rate limiting (Phase 7) ---
    # Counted per authenticated user, falling back to client IP. Redis-backed
    # and fail-open: if Redis is unreachable the limiter lets traffic through
    # rather than taking the API down with it.
    rate_limit_enabled: bool = True
    rate_limit_per_minute: int = 120
    # Agent queries cost model calls, so they get their own much tighter budget.
    rate_limit_agent_per_minute: int = 20
    # Credential endpoints are limited to blunt online guessing, not for load.
    rate_limit_auth_per_minute: int = 10

    # --- Compliance / safety (Phase 9) ---
    # Rule-based check on every generated answer before it is returned
    # — see app/agents/safety.py. Off only for tests that
    # need to exercise pre-safety-layer behaviour verbatim.
    content_safety_enabled: bool = True
    # Applied by document ingestion (app/rag/ingestion) — see app/core/pii.py.
    pii_redaction_enabled: bool = True

    # --- Observability ---
    otel_exporter_otlp_endpoint: str | None = None
    otel_service_name: str = "research-api"
    enable_otel: bool = False
    prometheus_multiproc_dir: str | None = None
    # Bearer token required to read /metrics. Unset (the default) leaves the
    # endpoint open, which is fine for a container-internal Prometheus scrape
    # but must be set whenever the API's port is reachable from outside the
    # deployment network.
    metrics_token: str | None = None

    # --- Derived properties ---
    @property
    def cors_origins_list(self) -> list[str]:
        """CORS origins split from the comma-separated string."""
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_test(self) -> bool:
        return self.env == "test"

    @property
    def is_prod(self) -> bool:
        return self.env == "production"

    @property
    def effective_database_url(self) -> str:
        if self.database_url:
            if self.should_use_local_sqlite_fallback(self.database_url):
                return self.local_sqlite_database_url
            return self.database_url
        return str(
            PostgresDsn.build(
                scheme="postgresql+asyncpg",
                username=self.postgres_user,
                password=self.postgres_password,
                host=self.postgres_host,
                port=self.postgres_port,
                path=self.postgres_db,
            )
        )

    @property
    def local_sqlite_database_url(self) -> str:
        db_path = Path(__file__).resolve().parents[2] / "dev.db"
        return f"sqlite+aiosqlite:///{db_path.as_posix()}"

    @property
    def uses_sqlite(self) -> bool:
        return self.effective_database_url.startswith("sqlite")

    def should_use_local_sqlite_fallback(self, database_url: str) -> bool:
        """Use SQLite for local dev when `.env` points to Docker-only service DNS."""
        if self.env != "development" or not self.local_sqlite_fallback:
            return False
        parsed = urlparse(database_url)
        return parsed.hostname in {"postgres", "db"} and not Path("/.dockerenv").exists()

    @field_validator("jwt_secret")
    @classmethod
    def _validate_secret(cls, v: str) -> str:
        # 32 chars matches the guidance in .env.example — enough entropy that
        # a brute-forced HS256 secret isn't a realistic attack even if it
        # somehow leaked (it also should never be brute-forceable in the
        # first place; this is a floor, not the whole defense).
        if len(v) < 32:
            raise ValueError("JWT_SECRET must be at least 32 characters")
        # Refuse the obvious placeholder used in the example file.
        if v.startswith("change-me"):
            raise ValueError("JWT_SECRET must be changed from the default placeholder")
        return v

    @model_validator(mode="after")
    def _refuse_published_secret_outside_dev(self) -> Settings:
        # Anyone who has read this repository can sign tokens with a secret
        # it publishes, so a deployed environment must not run on one. Local
        # development and tests may, so `cp .env.example .env` still starts.
        if self.env in ("staging", "production") and is_placeholder_secret(self.jwt_secret):
            raise ValueError(
                "JWT_SECRET is a published example or placeholder value; generate one with "
                "`python -c 'import secrets; print(secrets.token_urlsafe(48))'`"
            )
        return self


# Substrings that mark a secret as an example rather than a real key. The
# .env.example value, the CI and kind values, and anything copied from docs all
# contain one of them.
_PLACEHOLDER_MARKERS = ("change-me", "changeme", "dev-only", "insecure", "not-for-production")


def is_placeholder_secret(secret: str) -> bool:
    """True for a published example secret or one too repetitive to be random."""
    lowered = secret.lower()
    if any(marker in lowered for marker in _PLACEHOLDER_MARKERS):
        return True
    # A random 32+ character secret has far more distinct characters than
    # this; "aaaa…" or "12341234…" does not.
    return len(set(secret)) < 10


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings singleton."""
    return Settings()


def reset_settings_cache() -> None:
    """Test helper: clear the cached settings."""
    get_settings.cache_clear()
