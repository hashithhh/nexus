"""FastAPI dependencies: DB session, current user, role checks."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

from fastapi import Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.security import TokenError, decode_token
from app.db.session import get_db
from app.models.user import User, UserRole


async def get_current_user(
    db: AsyncSession = Depends(get_db),
    authorization: str | None = Header(default=None),
) -> User:
    """Resolve the bearer token to a User, raising 401 on any failure."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AuthenticationError("Missing or malformed Authorization header")
    token = authorization.split(" ", 1)[1].strip()
    try:
        payload = decode_token(token, expected_type="access")
    except TokenError as e:
        raise AuthenticationError(str(e)) from e

    user_id_raw = payload.get("sub")
    try:
        user_id = uuid.UUID(str(user_id_raw))
    except (ValueError, TypeError) as e:
        raise AuthenticationError("Invalid token subject") from e

    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("User not found or inactive")
    return user


def require_role(*allowed: UserRole) -> Callable[[User], Awaitable[User]]:
    """Dependency factory: ensure the current user has one of `allowed` roles."""

    async def _checker(user: User = Depends(get_current_user)) -> User:
        if user.is_superuser or user.role in allowed:
            return user
        raise AuthorizationError(
            "Insufficient permissions",
            required_roles=[r.value for r in allowed],
            actual_role=user.role.value,
        )

    return _checker


# Convenience exports used across routers
CurrentUser = Depends(get_current_user)
RequireAdmin = Depends(require_role(UserRole.ADMIN))
