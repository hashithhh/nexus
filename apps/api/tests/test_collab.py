"""Tests for the collaboration WebSocket layer.

ConnectionManager is exercised directly with fake sockets; the endpoint's
happy path (JWT + membership) is covered by the web client's e2e suite —
here we verify the reject path closes with the app-level 4401 code.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.api.routers.collab import ConnectionManager
from app.main import app


class FakeSocket:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[dict] = []
        self.fail = fail
        self.accepted = False

    async def accept(self) -> None:
        self.accepted = True

    async def send_json(self, message: dict) -> None:
        if self.fail:
            raise RuntimeError("socket closed")
        self.sent.append(message)


@pytest.mark.asyncio
async def test_broadcast_reaches_room_except_excluded():
    manager = ConnectionManager()
    ws_id = uuid.uuid4()
    a, b, c = FakeSocket(), FakeSocket(), FakeSocket()
    await manager.connect(ws_id, a, {"id": "u1", "email": "a@x.com"})
    await manager.connect(ws_id, b, {"id": "u2", "email": "b@x.com"})
    await manager.connect(ws_id, c, {"id": "u3", "email": "c@x.com"})

    await manager.broadcast(ws_id, "typing", {"sessionId": "s1"}, exclude=a)

    assert a.sent == []
    assert len(b.sent) == 1 and len(c.sent) == 1
    assert b.sent[0]["type"] == "typing"
    assert b.sent[0]["payload"] == {"sessionId": "s1"}
    assert "timestamp" in b.sent[0]


@pytest.mark.asyncio
async def test_dead_sockets_are_dropped_not_raised():
    manager = ConnectionManager()
    ws_id = uuid.uuid4()
    alive, dead = FakeSocket(), FakeSocket(fail=True)
    await manager.connect(ws_id, alive, {"id": "u1", "email": "a@x.com"})
    await manager.connect(ws_id, dead, {"id": "u2", "email": "b@x.com"})

    await manager.broadcast(ws_id, "presence_join", {})
    assert len(alive.sent) == 1

    # Dead socket was evicted; a second broadcast only targets the live one.
    await manager.broadcast(ws_id, "presence_leave", {})
    assert len(alive.sent) == 2
    assert manager.presence(ws_id) == [{"id": "u1", "email": "a@x.com"}]


@pytest.mark.asyncio
async def test_presence_deduplicates_users_and_disconnect_cleans_room():
    manager = ConnectionManager()
    ws_id = uuid.uuid4()
    tab1, tab2 = FakeSocket(), FakeSocket()
    info = {"id": "u1", "email": "a@x.com"}
    await manager.connect(ws_id, tab1, info)
    await manager.connect(ws_id, tab2, info)

    assert manager.presence(ws_id) == [info]

    manager.disconnect(ws_id, tab1)
    assert manager.presence(ws_id) == [info]
    manager.disconnect(ws_id, tab2)
    assert manager.presence(ws_id) == []
    # Empty rooms are pruned entirely.
    assert manager._rooms == {}


def test_socket_rejects_bad_token_with_4401():
    from starlette.websockets import WebSocketDisconnect

    client = TestClient(app)
    ws_id = uuid.uuid4()
    with (
        pytest.raises(WebSocketDisconnect) as exc_info,
        client.websocket_connect(f"/api/v1/ws/workspaces/{ws_id}?token=garbage"),
    ):
        pass
    assert exc_info.value.code == 4401
