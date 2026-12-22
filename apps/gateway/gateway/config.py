"""Gateway settings, read from GATEWAY_* environment variables.

Backends are a JSON list in GATEWAY_BACKENDS, for example:

    [{"name": "ollama", "kind": "ollama", "url": "http://ollama:11434",
      "model": "qwen3:4b-instruct-2507-q4_K_M", "aliases": ["default"],
      "max_concurrency": 1, "max_queue": 8, "priority": 0},
     {"name": "llamacpp", "kind": "llamacpp", "url": "http://llamacpp:8080",
      "model": "qwen3-4b", "aliases": ["default"], "priority": 1}]

A request names a model or an alias. Every healthy backend serving that name is
a candidate. With GATEWAY_ROUTING=least_latency (default) candidates are tried
in order of expected wait: (outstanding requests + 1) per slot, times the
backend's moving-average request time, so a GPU backend can carry a queue
before a CPU backend five times slower is worth using. With
GATEWAY_ROUTING=priority they are tried strictly by priority (lowest first), so
a lower-priority backend only sees traffic once the preferred one is full or
failing.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BackendKind = Literal["ollama", "llamacpp", "openai"]
Routing = Literal["least_latency", "priority"]

# Where each kind of server answers a cheap liveness probe. All three serve
# chat at the OpenAI-compatible /v1/chat/completions.
HEALTH_PATHS: dict[str, str] = {
    "ollama": "/api/tags",
    "llamacpp": "/health",
    "openai": "/v1/models",
}


class BackendConfig(BaseModel):
    name: str = Field(min_length=1)
    kind: BackendKind = "openai"
    url: str = Field(min_length=1, description="Base URL, without /v1.")
    model: str = Field(min_length=1, description="Model name sent upstream.")
    aliases: list[str] = Field(default_factory=list)
    # A CPU-only server generates one sequence at a time efficiently; extra
    # concurrent requests only slow every stream down. Queue them instead.
    max_concurrency: int = Field(default=1, ge=1)
    max_queue: int = Field(default=8, ge=0)
    priority: int = 0
    api_key: str = ""
    request_timeout_seconds: float = Field(default=300, gt=0)

    def serves(self, model: str) -> bool:
        return model == self.model or model in self.aliases


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GATEWAY_", extra="ignore")

    backends: list[BackendConfig] = Field(default_factory=list)
    routing: Routing = "least_latency"
    # Optional bearer token required from callers. Empty disables the check,
    # which is only appropriate on a private network.
    api_key: str = ""
    # How long a request may wait for a free slot before trying the next
    # backend; the request fails with 503 once every candidate timed out.
    queue_timeout_seconds: float = Field(default=30, gt=0)
    # An admitted request that produces no token within this window counts as
    # a backend failure and falls back, since nothing has reached the caller.
    first_token_timeout_seconds: float = Field(default=120, gt=0)
    health_interval_seconds: float = Field(default=5, gt=0)
    health_timeout_seconds: float = Field(default=2, gt=0)
    # Consecutive failed probes or requests before a backend is taken out of
    # rotation. One success puts it back.
    unhealthy_after: int = Field(default=2, ge=1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
