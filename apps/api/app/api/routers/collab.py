"""Real-time collaboration over WebSockets — Phase 5.

One socket per (workspace, tab). Members connect to
``/api/v1/ws/workspaces/{workspace_id}?token=<access JWT>`` (query-string
auth because browsers cannot set headers on WebSocket upgrades).

Server → client events share one envelope:
    {"type": str, "payload": dict, "user": {...} | None, "timestamp": iso8601}

Types today: presence_state, presence_join, presence_leave, typing,
session_shared, session_unshared, member_added, member_removed,
member_role_changed. Client → server: {"type": "typing", ...} is
rebroadcast to the rest of the room; anything else is ignored.

The registry is in-process. With multiple API replicas, presence and
broadcasts need Redis pub/sub — tracked in ROADMAP, not needed for the
single-container compose deployment.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.core.logging import get_logger
from app.core.security import TokenError, decode_token
from app.db.session import get_session_factory
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember

logger = get_logger(__name__)

router = APIRouter()


class ConnectionManager:
    """Tracks live sockets per workspace and fans events out to them."""

    def __init__(self) -> None:
        self._rooms: dict[uuid.UUID, dict[WebSocket, dict]] = {}

    def presence(self, workspace_id: uuid.UUID) -> list[dict]:
        """Unique users currently connected to a workspace room."""
        seen: dict[str, dict] = {}
        for info in self._rooms.get(workspace_id, {}).values():
            seen[info["id"]] = info
        return list(seen.values())

    async def connect(self, workspace_id: uuid.UUID, socket: WebSocket, user_info: dict) -> None:
        await socket.accept()
        self._rooms.setdefault(workspace_id, {})[socket] = user_info

    def disconnect(self, workspace_id: uuid.UUID, socket: WebSocket) -> dict | None:
        room = self._rooms.get(workspace_id)
        if room is None:
            return None
        info = room.pop(socket, None)
        if not room:
            self._rooms.pop(workspace_id, None)
        return info

    async def broadcast(
        self,
        workspace_id: uuid.UUID,
        event_type: str,
        payload: dict,
        *,
        user: dict | None = None,
        exclude: WebSocket | None = None,
    ) -> None:
        """Best-effort fan-out; dead sockets are dropped, never raised."""
        room = self._rooms.get(workspace_id)
        if not room:
            return
        message = {
            "type": event_type,
            "payload": payload,
            "user": user,
            "timestamp": datetime.now(UTC).isoformat(),
        }
        for socket in list(room.keys()):
            if socket is exclude:
                continue
            try:
                await socket.send_json(message)
            except Exception:
                room.pop(socket, None)


manager = ConnectionManager()


async def _authorize(workspace_id: uuid.UUID, token: str) -> dict | None:
    """Validate the JWT and workspace membership. Returns user info or None."""
    try:
        payload = decode_token(token, expected_type="access")
        user_id = uuid.UUID(str(payload.get("sub")))
    except (TokenError, ValueError, TypeError):
        return None
    factory = get_session_factory()
    async with factory() as db:
        user = await db.get(User, user_id)
        if user is None or not user.is_active:
            return None
        membership = (
            await db.execute(
                select(WorkspaceMember)
                .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
                .where(
                    WorkspaceMember.workspace_id == workspace_id,
                    WorkspaceMember.user_id == user.id,
                    Workspace.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if membership is None:
            return None
        return {
            "id": str(user.id),
            "email": user.email,
            "name": user.full_name,
            "role": membership.role.value,
        }


@router.websocket("/ws/workspaces/{workspace_id}")
async def workspace_socket(
    socket: WebSocket,
    workspace_id: uuid.UUID,
    token: str = Query(default=""),
) -> None:
    user_info = await _authorize(workspace_id, token)
    if user_info is None:
        # 4401: app-level "unauthorized" close code (browsers can't read 401s
        # on failed upgrades, but they do get the close code).
        await socket.close(code=4401)
        return

    await manager.connect(workspace_id, socket, user_info)
    await socket.send_json(
        {
            "type": "presence_state",
            "payload": {"users": manager.presence(workspace_id)},
            "user": None,
            "timestamp": datetime.now(UTC).isoformat(),
        }
    )
    await manager.broadcast(workspace_id, "presence_join", {}, user=user_info, exclude=socket)
    try:
        while True:
            incoming = await socket.receive_json()
            if isinstance(incoming, dict) and incoming.get("type") == "typing":
                await manager.broadcast(
                    workspace_id,
                    "typing",
                    {"sessionId": incoming.get("sessionId")},
                    user=user_info,
                    exclude=socket,
                )
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.warning("workspace_socket_error", workspace_id=str(workspace_id))
    finally:
        manager.disconnect(workspace_id, socket)
        await manager.broadcast(workspace_id, "presence_leave", {}, user=user_info)
