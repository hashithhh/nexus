"""Application configuration.

All settings are loaded from environment variables (or `.env`) and validated at
startup via pydantic-settings. The application fails fast on invalid config.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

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
        env_file=".env",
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
    jwt_secret: str = Field(min_length=16)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    password_min_length: int = 8

    # --- Postgres ---
    postgres_user: str = "research"
    postgres_password: str = "research"
    postgres_db: str = "research_platform"
    postgres_host: str = "postgres"
    postgres_port: int = 5432
    database_url: str | None = None
    database_echo: bool = False
    database_pool_size: int = 10
    database_max_overflow: int = 20

    # --- Redis ---
    redis_url: RedisDsn = RedisDsn.build(scheme="redis", host="redis", port=6379, path="/0")

    # --- Neo4j ---
    neo4j_uri: str = "bolt://neo4j:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "neo4jpassword"

    # --- Weaviate ---
    weaviate_url: str = "http://weaviate:8080"
    weaviate_grpc_url: str = "http://weaviate:50051"
    weaviate_api_key: str | None = None

    # --- Observability ---
    otel_exporter_otlp_endpoint: str | None = None
    otel_service_name: str = "research-api"
    enable_otel: bool = False
    prometheus_multiproc_dir: str | None = None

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

    @field_validator("jwt_secret")
    @classmethod
    def _validate_secret(cls, v: str) -> str:
        if len(v) < 16:
            raise ValueError("JWT_SECRET must be at least 16 characters")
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
