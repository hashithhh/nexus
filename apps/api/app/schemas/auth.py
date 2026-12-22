"""Auth-related request/response schemas."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import (
    ConfigDict,
    EmailStr,
    Field,
    field_serializer,
    field_validator,
)

from app.core.config import get_settings
from app.models.user import UserRole
from app.schemas.common import APIModel


class UserCreate(APIModel):
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)
    full_name: str | None = Field(default=None, max_length=255)
    role: UserRole = UserRole.RESEARCHER

    @field_validator("password")
    @classmethod
    def _validate_password(cls, v: str) -> str:
        settings = get_settings()
        if len(v) < settings.password_min_length:
            raise ValueError(f"Password must be at least {settings.password_min_length} characters")
        if v.lower() in {"password", "12345678", "password123"}:
            raise ValueError("Password is too common")
        return v


class UserLogin(APIModel):
    email: EmailStr
    password: str


class UserUpdate(APIModel):
    full_name: str | None = Field(default=None, max_length=255)
    is_active: bool | None = None


class UserRead(APIModel):
    """Public user representation."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    full_name: str | None
    role: UserRole
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None

    @field_serializer("created_at", "last_login_at")
    def _pin_utc(self, value: datetime | None) -> datetime | None:
        # SQLite returns naive datetimes; without tzinfo the browser parses
        # them as local time and timestamps drift by the UTC offset.
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value


class TokenResponse(APIModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserRead


class TokenPair(APIModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class RefreshRequest(APIModel):
    refresh_token: str


class LogoutRequest(APIModel):
    """Optional: the refresh token to revoke.

    Older clients that predate revocation may call /auth/logout with no body
    at all — the field is optional so that keeps working, it just means
    nothing gets revoked server-side for that call.
    """

    refresh_token: str | None = None
