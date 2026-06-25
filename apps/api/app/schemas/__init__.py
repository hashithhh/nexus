"""Pydantic v2 request/response schemas."""

from app.schemas.auth import (
    TokenPair,
    TokenResponse,
    UserCreate,
    UserLogin,
    UserRead,
    UserUpdate,
)
from app.schemas.common import Message

__all__ = [
    "Message",
    "TokenPair",
    "TokenResponse",
    "UserCreate",
    "UserLogin",
    "UserRead",
    "UserUpdate",
]
