"""Auth service: registration, authentication, token issuance, refresh."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError, ConflictError
from app.core.security import (
    TokenError,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.models.user import User, UserRole
from app.schemas.auth import (
    RefreshRequest,
    TokenPair,
    TokenResponse,
    UserCreate,
    UserLogin,
    UserRead,
)


class AuthService:
    """Encapsulates authentication business logic (no HTTP concerns)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def register(self, payload: UserCreate, *, role: UserRole | None = None) -> User:
        existing = await self.db.execute(select(User).where(User.email == payload.email))
        if existing.scalar_one_or_none() is not None:
            raise ConflictError("A user with that email already exists")

        user = User(
            email=payload.email,
            full_name=payload.full_name,
            hashed_password=hash_password(payload.password),
            role=role or payload.role,
            is_active=True,
        )
        self.db.add(user)
        await self.db.flush()
        await self.db.refresh(user)
        return user

    async def authenticate(self, payload: UserLogin) -> User:
        result = await self.db.execute(select(User).where(User.email == payload.email))
        user = result.scalar_one_or_none()
        if user is None or not verify_password(payload.password, user.hashed_password):
            raise AuthenticationError("Invalid email or password")
        if not user.is_active:
            raise AuthenticationError("Account is disabled")
        user.last_login_at = datetime.now(UTC)
        await self.db.flush()
        return user

    async def issue_tokens(self, user: User) -> TokenPair:
        settings = get_settings()
        access = create_access_token(
            str(user.id),
            scopes=[user.role.value],
            extra={"email": user.email, "role": user.role.value},
        )
        refresh = create_refresh_token(str(user.id))
        return TokenPair(
            access_token=access,
            refresh_token=refresh,
            expires_in=settings.access_token_expire_minutes * 60,
        )

    async def login(self, payload: UserLogin) -> TokenResponse:
        user = await self.authenticate(payload)
        pair = await self.issue_tokens(user)
        return TokenResponse(
            access_token=pair.access_token,
            refresh_token=pair.refresh_token,
            expires_in=pair.expires_in,
            user=UserRead.model_validate(user),
        )

    async def refresh(self, payload: RefreshRequest) -> TokenPair:
        try:
            decoded = decode_token(payload.refresh_token, expected_type="refresh")
        except TokenError as e:
            raise AuthenticationError(str(e)) from e

        try:
            user_id = uuid.UUID(str(decoded.get("sub")))
        except (ValueError, TypeError) as e:
            raise AuthenticationError("Invalid refresh token subject") from e

        user = await self.db.get(User, user_id)
        if user is None or not user.is_active:
            raise AuthenticationError("User not found or inactive")
        return await self.issue_tokens(user)
