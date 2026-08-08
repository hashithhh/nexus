"""Workspace CRUD and membership management — Phase 5 collaboration layer.

Access rules (enforced via require_workspace_role):
* viewer  — read workspace and member list
* member  — everything viewer can, plus share content into the workspace
* admin   — manage members and workspace metadata
* owner   — delete the workspace; role cannot be changed or removed
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_workspace_role
from app.api.routers.collab import manager
from app.core.audit import record as audit_record
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.db.session import get_db
from app.models.chat import ChatSession
from app.models.rag import Memory
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember, WorkspaceRole
from app.schemas.common import Message
from app.schemas.memories import MemoryListResponse, MemoryRead
from app.schemas.sessions import SessionListResponse, SessionRead
from app.schemas.workspaces import (
    MemberInvite,
    MemberRead,
    MemberRoleUpdate,
    WorkspaceCreate,
    WorkspaceRead,
    WorkspaceUpdate,
)

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


async def _member_count(db: AsyncSession, workspace_id: uuid.UUID) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(WorkspaceMember)
        .where(WorkspaceMember.workspace_id == workspace_id)
    )
    return int(result.scalar_one())


def _to_read(workspace: Workspace, my_role: WorkspaceRole, member_count: int) -> WorkspaceRead:
    return WorkspaceRead(
        id=workspace.id,
        name=workspace.name,
        description=workspace.description,
        owner_id=workspace.owner_id,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
        my_role=my_role,
        member_count=member_count,
    )


@router.post("", response_model=WorkspaceRead, status_code=status.HTTP_201_CREATED)
async def create_workspace(
    payload: WorkspaceCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> WorkspaceRead:
    workspace = Workspace(name=payload.name, description=payload.description, owner_id=user.id)
    db.add(workspace)
    await db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER))
    await audit_record(
        db,
        action="workspace.created",
        resource_type="workspace",
        actor=user,
        resource_id=workspace.id,
        workspace_id=workspace.id,
    )
    await db.commit()
    await db.refresh(workspace)
    return _to_read(workspace, WorkspaceRole.OWNER, 1)


@router.get("", response_model=list[WorkspaceRead])
async def list_my_workspaces(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[WorkspaceRead]:
    result = await db.execute(
        select(Workspace, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user.id, Workspace.deleted_at.is_(None))
        .order_by(Workspace.created_at)
    )
    rows = result.all()
    out: list[WorkspaceRead] = []
    for workspace, role in rows:
        count = await _member_count(db, workspace.id)
        out.append(_to_read(workspace, role, count))
    return out


@router.get("/{workspace_id}", response_model=WorkspaceRead)
async def get_workspace(
    workspace_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    member: WorkspaceMember = Depends(require_workspace_role(WorkspaceRole.VIEWER)),
) -> WorkspaceRead:
    workspace = await db.get(Workspace, workspace_id)
    if workspace is None or workspace.deleted_at is not None:
        raise NotFoundError("Workspace not found")
    return _to_read(workspace, member.role, await _member_count(db, workspace_id))


@router.patch("/{workspace_id}", response_model=WorkspaceRead)
async def update_workspace(
    workspace_id: uuid.UUID,
    payload: WorkspaceUpdate,
    db: AsyncSession = Depends(get_db),
    member: WorkspaceMember = Depends(require_workspace_role(WorkspaceRole.ADMIN)),
    user: User = Depends(get_current_user),
) -> WorkspaceRead:
    workspace = await db.get(Workspace, workspace_id)
    if workspace is None or workspace.deleted_at is not None:
        raise NotFoundError("Workspace not found")
    if payload.name is not None:
        workspace.name = payload.name
    if payload.description is not None:
        workspace.description = payload.description
    await audit_record(
        db,
        action="workspace.updated",
        resource_type="workspace",
        actor=user,
        resource_id=workspace.id,
        workspace_id=workspace.id,
    )
    await db.commit()
    await db.refresh(workspace)
    return _to_read(workspace, member.role, await _member_count(db, workspace_id))


@router.delete("/{workspace_id}", response_model=Message)
async def delete_workspace(
    workspace_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    member: WorkspaceMember = Depends(require_workspace_role(WorkspaceRole.OWNER)),
    user: User = Depends(get_current_user),
) -> Message:
    workspace = await db.get(Workspace, workspace_id)
    if workspace is None or workspace.deleted_at is not None:
        raise NotFoundError("Workspace not found")
    workspace.deleted_at = func.now()
    await audit_record(
        db,
        action="workspace.deleted",
        resource_type="workspace",
        actor=user,
        resource_id=workspace.id,
        workspace_id=workspace.id,
    )
    await db.commit()
    return Message(message="Workspace deleted")


@router.get("/{workspace_id}/sessions", response_model=SessionListResponse)
async def list_shared_sessions(
    workspace_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    _member: WorkspaceMember = Depends(require_workspace_role(WorkspaceRole.VIEWER)),
) -> SessionListResponse:
    """Sessions shared with this workspace, most recently updated first."""
    base = select(ChatSession).where(
        ChatSession.workspace_id == workspace_id,
        ChatSession.deleted_at.is_(None),
    )
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    rows = (
        (await db.execute(base.order_by(ChatSession.updated_at.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return SessionListResponse(
        items=[SessionRead.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{workspace_id}/memories", response_model=MemoryListResponse)
async def list_shared_memories(
    workspace_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    _member: WorkspaceMember = Depends(require_workspace_role(WorkspaceRole.VIEWER)),
) -> MemoryListResponse:
    """Memories shared with this workspace (team memory), newest first."""
    base = select(Memory).where(Memory.workspace_id == workspace_id)
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    rows = (
        (await db.execute(base.order_by(Memory.created_at.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return MemoryListResponse(
        items=[MemoryRead.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{workspace_id}/members", response_model=list[MemberRead])
async def list_members(
    workspace_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _member: WorkspaceMember = Depends(require_workspace_role(WorkspaceRole.VIEWER)),
) -> list[MemberRead]:
    result = await db.execute(
        select(WorkspaceMember, User)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(WorkspaceMember.created_at)
    )
    return [
        MemberRead(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=membership.role,
            joined_at=membership.created_at,
        )
        for membership, user in result.all()
    ]


@router.post(
    "/{workspace_id}/members", response_model=MemberRead, status_code=status.HTTP_201_CREATED
)
async def invite_member(
    workspace_id: uuid.UUID,
    payload: MemberInvite,
    db: AsyncSession = Depends(get_db),
    member: WorkspaceMember = Depends(require_workspace_role(WorkspaceRole.ADMIN)),
    actor: User = Depends(get_current_user),
) -> MemberRead:
    if payload.role == WorkspaceRole.OWNER:
        raise ValidationError("Cannot invite a member as owner")
    # Case-insensitive match: emails are stored as entered at registration,
    # so an invite must not miss a user who signed up with any capitals.
    result = await db.execute(
        select(User).where(func.lower(User.email) == str(payload.email).lower())
    )
    invitee = result.scalar_one_or_none()
    if invitee is None or not invitee.is_active:
        raise NotFoundError("No active user with that email")
    existing = await db.execute(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == invitee.id,
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise ConflictError("User is already a member")
    membership = WorkspaceMember(
        workspace_id=workspace_id,
        user_id=invitee.id,
        role=payload.role,
        invited_by=member.user_id,
    )
    db.add(membership)
    await audit_record(
        db,
        action="workspace.member.invited",
        resource_type="workspace_member",
        actor=actor,
        resource_id=invitee.id,
        workspace_id=workspace_id,
        detail={"invited_email": invitee.email, "role": membership.role.value},
    )
    await db.commit()
    await db.refresh(membership)
    await manager.broadcast(
        workspace_id,
        "member_added",
        {"email": invitee.email, "role": membership.role.value},
    )
    return MemberRead(
        user_id=invitee.id,
        email=invitee.email,
        full_name=invitee.full_name,
        role=membership.role,
        joined_at=membership.created_at,
    )


@router.patch("/{workspace_id}/members/{user_id}", response_model=MemberRead)
async def update_member_role(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: MemberRoleUpdate,
    db: AsyncSession = Depends(get_db),
    _member: WorkspaceMember = Depends(require_workspace_role(WorkspaceRole.ADMIN)),
    actor: User = Depends(get_current_user),
) -> MemberRead:
    if payload.role == WorkspaceRole.OWNER:
        raise ValidationError("Ownership transfer is not supported via role change")
    result = await db.execute(
        select(WorkspaceMember, User)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
        )
    )
    row = result.first()
    if row is None:
        raise NotFoundError("Member not found")
    membership, target_user = row
    if membership.role == WorkspaceRole.OWNER:
        raise ValidationError("The owner's role cannot be changed")
    membership.role = payload.role
    await audit_record(
        db,
        action="workspace.member.role_changed",
        resource_type="workspace_member",
        actor=actor,
        resource_id=target_user.id,
        workspace_id=workspace_id,
        detail={"new_role": membership.role.value},
    )
    await db.commit()
    await db.refresh(membership)
    await manager.broadcast(
        workspace_id,
        "member_role_changed",
        {"userId": str(target_user.id), "role": membership.role.value},
    )
    return MemberRead(
        user_id=target_user.id,
        email=target_user.email,
        full_name=target_user.full_name,
        role=membership.role,
        joined_at=membership.created_at,
    )


@router.delete("/{workspace_id}/members/{user_id}", response_model=Message)
async def remove_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    member: WorkspaceMember = Depends(require_workspace_role(WorkspaceRole.VIEWER)),
    actor: User = Depends(get_current_user),
) -> Message:
    # Self-removal (leave) is allowed at any role; removing others needs admin.
    if user_id != member.user_id and member.role not in (
        WorkspaceRole.ADMIN,
        WorkspaceRole.OWNER,
    ):
        raise ValidationError("Only admins can remove other members")
    result = await db.execute(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
        )
    )
    membership = result.scalar_one_or_none()
    if membership is None:
        raise NotFoundError("Member not found")
    if membership.role == WorkspaceRole.OWNER:
        raise ValidationError("The owner cannot be removed; delete the workspace instead")
    await db.delete(membership)
    await audit_record(
        db,
        action="workspace.member.removed",
        resource_type="workspace_member",
        actor=actor,
        resource_id=user_id,
        workspace_id=workspace_id,
        detail={"self_removal": user_id == actor.id},
    )
    await db.commit()
    await manager.broadcast(workspace_id, "member_removed", {"userId": str(user_id)})
    return Message(message="Member removed")
