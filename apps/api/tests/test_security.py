"""Unit tests for password hashing and JWT helpers."""

from __future__ import annotations

import pytest

from app.core.security import (
    TokenError,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)


def test_password_hash_and_verify():
    plain = "MyP@ssw0rd-2026"
    hashed = hash_password(plain)
    assert hashed != plain
    assert verify_password(plain, hashed) is True
    assert verify_password("wrong", hashed) is False


def test_hash_is_unique_per_call():
    a = hash_password("same-password-1")
    b = hash_password("same-password-1")
    assert a != b  # bcrypt salt randomization


def test_access_token_roundtrip():
    token = create_access_token("user-123", scopes=["researcher"])
    payload = decode_token(token, expected_type="access")
    assert payload["sub"] == "user-123"
    assert payload["type"] == "access"
    assert payload["scopes"] == ["researcher"]


def test_refresh_token_roundtrip():
    token = create_refresh_token("user-456")
    payload = decode_token(token, expected_type="refresh")
    assert payload["sub"] == "user-456"
    assert payload["type"] == "refresh"


def test_token_type_mismatch_raises():
    access = create_access_token("u")
    with pytest.raises(TokenError):
        decode_token(access, expected_type="refresh")


def test_invalid_token_raises():
    with pytest.raises(TokenError):
        decode_token("garbage", expected_type="access")
