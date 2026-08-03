"""FastAPI dependencies: DB session, current user, role checks."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AuthenticationError, AuthorizationError, NotFoundError
from app.core.logging import get_logger
from app.core.security import TokenError, decode_token
from app.db.session import get_db
from app.models.user import User, UserRole
from app.models.workspace import ROLE_RANK, Workspace, WorkspaceMember, WorkspaceRole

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


async def member_workspace_ids(db: AsyncSession, user_id: uuid.UUID) -> list[uuid.UUID]:
    """Return the ids of every live workspace the user belongs to.

    Membership at any role (owner/admin/member/viewer) grants read access to
    that workspace's shared content, so this is the authoritative scope for
    team-memory retrieval. Users never see workspaces they are not a member
    of, which keeps team memory isolated across workspaces.
    """
    result = await db.execute(
        select(WorkspaceMember.workspace_id)
        .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
        .where(
            WorkspaceMember.user_id == user_id,
            Workspace.deleted_at.is_(None),
        )
    )
    return list(result.scalars().all())


async def require_share_rights(
    db: AsyncSession, user: User, workspace_id: uuid.UUID
) -> WorkspaceMember:
    """Sharing content into a workspace requires MEMBER or higher there.

    Plain helper (not a dependency): callers pass the target workspace id
    from a request body rather than the path.
    """
    result = await db.execute(
        select(WorkspaceMember)
        .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
        .where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user.id,
            Workspace.deleted_at.is_(None),
        )
    )
    member = result.scalar_one_or_none()
    if member is None:
        raise NotFoundError("Workspace not found")
    if ROLE_RANK[member.role] < ROLE_RANK[WorkspaceRole.MEMBER]:
        raise AuthorizationError(
            "Viewers cannot share content into a workspace",
            required_role=WorkspaceRole.MEMBER.value,
            actual_role=member.role.value,
        )
    return member


def require_workspace_role(
    min_role: WorkspaceRole,
) -> Callable[..., Awaitable[WorkspaceMember]]:
    """Dependency factory: resolve `{workspace_id}` and enforce a minimum role.

    Returns the caller's membership row (workspace relationship loaded).
    Non-members get 404 (not 403) so workspace existence isn't leaked.
    """

    async def _checker(
        workspace_id: uuid.UUID,
        db: AsyncSession = Depends(get_db),
        user: User = Depends(get_current_user),
    ) -> WorkspaceMember:
        result = await db.execute(
            select(WorkspaceMember)
            .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == user.id,
                Workspace.deleted_at.is_(None),
            )
        )
        member = result.scalar_one_or_none()
        if member is None:
            raise NotFoundError("Workspace not found")
        if ROLE_RANK[member.role] < ROLE_RANK[min_role]:
            raise AuthorizationError(
                "Insufficient workspace permissions",
                required_role=min_role.value,
                actual_role=member.role.value,
            )
        return member

    return _checker


# Convenience exports used across routers
CurrentUser = Depends(get_current_user)
RequireAdmin = Depends(require_role(UserRole.ADMIN))
