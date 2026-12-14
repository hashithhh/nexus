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
    # Optional explicit provider override (openai | anthropic | groq | together).
    # When unset, the provider is inferred from the model name, then from
    # whichever single API key is configured.
    llm_provider: str | None = None

    # --- RAG / Embeddings ---
    # auto → OpenAI when OPENAI_API_KEY is set, else the offline hash provider
    # (which has no semantic content — see rag/embeddings/service.py).
    # Force one with "openai" or "local".
    embedding_provider: str = "auto"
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
    memory_retrieval_top_k: int = 5
    memory_retrieval_score_threshold: float = 0.15
    memory_extraction_enabled: bool = True

    # --- Memory pipeline (Phase 3, Milestone 3) ---
    # Composite ranking: score = w_sim*similarity + w_imp*importance + w_rec*recency.
    memory_ranking_similarity_weight: float = 0.55
    memory_ranking_importance_weight: float = 0.25
    memory_ranking_recency_weight: float = 0.20
    memory_recency_half_life_days: float = 30.0
    memory_min_combined_score: float = 0.2
    memory_result_dedup_threshold: float = 0.75
    # Evolution thresholds (cosine similarity of stored vs candidate content).
    memory_duplicate_threshold: float = 0.95
    memory_merge_threshold: float = 0.90
    # Fusion: hard cap on memory context injected into prompts (~4 chars/token).
    memory_context_token_budget: int = 600
    # Extraction: drop candidates below this importance; record interaction summaries.
    memory_extraction_min_importance: float = 0.25
    memory_capture_interactions: bool = True
    # Decay: prune memories once decayed importance falls below the floor.
    memory_decay_enabled: bool = True
    memory_decay_half_life_days: float = 45.0
    memory_decay_prune_floor: float = 0.05
    memory_decay_min_age_days: float = 30.0

    # --- Attribution (Phase 6) ---
    # Causal attribution runs entirely off the request path. When disabled, the
    # capture scheduler is a no-op and no attribution rows are written.
    attribution_enabled: bool = True
    # A claim scoring below this support is treated as ungrounded by the
    # retrieved set — the hallucination signal surfaced to callers.
    attribution_support_threshold: float = 0.35
    # Edges below this causal score are noise and are not persisted.
    attribution_edge_min_causal_score: float = 0.05
    # Recalibration: below this many measured retrievals the learner declines to
    # train, so early noise never reshapes ranking.
    recalibration_min_samples: int = 20
    # Training runs periodically in the background. It only writes weight sets;
    # whether they reach ranking is a separate switch (recalibration_enabled),
    # so leaving training on costs nothing but keeps the loop closed.
    recalibration_training_enabled: bool = True
    recalibration_train_interval_minutes: float = 60.0
    # Hysteresis. A freshly trained weight set only goes live if it beats the
    # incumbent on held-out data by this margin (mean log loss). Without it a
    # single unlucky training round could flip ranking; with it, ranking only
    # moves on evidence that the challenger is genuinely better.
    recalibration_promotion_margin: float = 0.01
    # Applying learned weights is the one part of Phase 6 on the request path,
    # so it is opt-in. Off (or untrained) means ranking is exactly Phase 3's.
    recalibration_enabled: bool = False
    # Share of the final score taken from the learned model; the remainder
    # stays with the existing hybrid + rerank blend.
    recalibration_blend_weight: float = 0.5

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
    # Rule-based check on every generated answer before it is returned or
    # stored to memory — see app/agents/safety.py. Off only for tests that
    # need to exercise pre-safety-layer behaviour verbatim.
    content_safety_enabled: bool = True
    # Shared by document ingestion (app/rag/ingestion) and memory storage
    # (app/memory/persistent.py) — see app/core/pii.py.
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


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings singleton."""
    return Settings()


def reset_settings_cache() -> None:
    """Test helper: clear the cached settings."""
    get_settings.cache_clear()
