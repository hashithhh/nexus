"""A deployed environment refuses JWT secrets the repository publishes."""

from __future__ import annotations

import secrets

import pytest
from pydantic import ValidationError

from app.core.config import Settings, is_placeholder_secret

EXAMPLE_SECRET = "dev-only-insecure-jwt-secret-minimum-32-chars"  # .env.example


@pytest.mark.parametrize(
    "secret",
    [
        EXAMPLE_SECRET,
        "change-me-to-a-long-random-string-please",
        "kind-only-secret-not-for-production-use-32",
        "ci-secret-NOT-FOR-PRODUCTION-use-32chars",
        "a" * 48,
        "12341234123412341234123412341234",
    ],
)
@pytest.mark.parametrize("env", ["staging", "production"])
def test_deployed_env_refuses_placeholder_secret(env: str, secret: str) -> None:
    with pytest.raises(ValidationError, match="placeholder"):
        Settings(env=env, jwt_secret=secret)


@pytest.mark.parametrize("env", ["development", "test"])
def test_local_env_accepts_the_example_secret(env: str) -> None:
    assert Settings(env=env, jwt_secret=EXAMPLE_SECRET).jwt_secret == EXAMPLE_SECRET


def test_deployed_env_accepts_a_random_secret() -> None:
    secret = secrets.token_urlsafe(48)
    assert not is_placeholder_secret(secret)
    assert Settings(env="production", jwt_secret=secret).jwt_secret == secret


def test_the_example_file_secret_is_recognised() -> None:
    """Guards against .env.example changing to a value the check misses."""
    from pathlib import Path

    example = Path(__file__).resolve().parents[3] / ".env.example"
    line = next(line for line in example.read_text().splitlines() if line.startswith("JWT_SECRET="))
    assert is_placeholder_secret(line.split("=", 1)[1])
