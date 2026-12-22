"""Auth service: registration, authentication, token issuance, refresh."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record as audit_record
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
from app.core.token_revocation import (
    Consumption,
    consume_refresh_token,
    is_family_revoked,
    revoke_family,
    revoke_refresh_token,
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
        await audit_record(
            self.db,
            action="auth.user.registered",
            resource_type="user",
            actor=user,
            resource_id=user.id,
        )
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
        await audit_record(
            self.db,
            action="auth.user.login_succeeded",
            resource_type="user",
            actor=user,
            resource_id=user.id,
        )
        return user

    async def issue_tokens(self, user: User, *, family: str | None = None) -> TokenPair:
        settings = get_settings()
        access = create_access_token(
            str(user.id),
            scopes=[user.role.value],
            extra={"email": user.email, "role": user.role.value},
        )
        refresh = create_refresh_token(str(user.id), family=family)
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

        jti = str(decoded.get("jti") or "")
        if not jti:
            raise AuthenticationError("Invalid refresh token")
        # Tokens issued before families existed start their own family.
        family = str(decoded.get("fam") or jti)
        try:
            user_id = uuid.UUID(str(decoded.get("sub")))
        except (ValueError, TypeError) as e:
            raise AuthenticationError("Invalid refresh token subject") from e

        if await is_family_revoked(family):
            raise AuthenticationError("Refresh token has been revoked")
        remaining = int(float(decoded["exp"]) - datetime.now(UTC).timestamp())
        outcome = await consume_refresh_token(jti, remaining)
        if outcome is Consumption.REUSED:
            # Someone replayed a rotated token: end the session for everyone
            # holding it. The family can outlive this token, so deny it for a
            # full refresh lifetime.
            await revoke_family(family, get_settings().refresh_token_expire_days * 86_400)
            await audit_record(
                self.db,
                action="auth.token.reuse_detected",
                resource_type="user",
                resource_id=user_id,
                detail={"family": family},
            )
            # Commit now: the error below rolls back the request's session.
            await self.db.commit()
            raise AuthenticationError("Refresh token has already been used")
        if outcome is not Consumption.FIRST_USE:
            raise AuthenticationError("Refresh token has been revoked")

        user = await self.db.get(User, user_id)
        if user is None or not user.is_active:
            raise AuthenticationError("User not found or inactive")
        await audit_record(
            self.db,
            action="auth.token.refreshed",
            resource_type="user",
            actor=user,
            resource_id=user.id,
        )
        return await self.issue_tokens(user, family=family)

    async def logout(self, actor: User, refresh_token: str | None) -> None:
        """Revoke ``refresh_token`` (if any) and record the logout.

        Best-effort on the token: an invalid, expired, or missing refresh
        token means there is nothing to revoke, not an error — logout always
        succeeds from the caller's point of view. The access token that
        authenticated this call is left to expire on its own (see
        `app.core.token_revocation` for why access tokens aren't denylisted).
        """
        if refresh_token:
            try:
                decoded = decode_token(refresh_token, expected_type="refresh")
            except TokenError:
                decoded = None
            if decoded is not None:
                jti = decoded.get("jti")
                exp = decoded.get("exp")
                if jti and exp:
                    ttl = int(exp - datetime.now(UTC).timestamp())
                    await revoke_refresh_token(str(jti), ttl)
                    # End the session, not just this token: refresh tokens
                    # rotated from the same login stop working too.
                    family = decoded.get("fam")
                    if family:
                        await revoke_family(
                            str(family), get_settings().refresh_token_expire_days * 86_400
                        )
        await audit_record(
            self.db,
            action="auth.user.logout",
            resource_type="user",
            actor=actor,
            resource_id=actor.id,
        )
