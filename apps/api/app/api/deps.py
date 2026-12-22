"""FastAPI dependencies: current user and role checks."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.logging import get_logger
from app.core.security import TokenError, decode_token
from app.db.session import get_db
from app.models.user import User, UserRole

logger = get_logger(__name__)
bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(get_db),
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Security(bearer_scheme),
    ] = None,
) -> User:
    """Resolve the bearer token to a User, raising 401 on any failure."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        logger.warning(
            "authorization_header_missing_or_malformed",
            path=str(request.url.path),
            header_names=list(request.headers.keys()),
            has_authorization="authorization" in request.headers,
        )
        raise AuthenticationError("Missing or malformed Authorization header")
    token = credentials.credentials.strip()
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


CurrentUser = Depends(get_current_user)
RequireAdmin = Depends(require_role(UserRole.ADMIN))
