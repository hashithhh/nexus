"""Phase 9 — audit logging.

An audit log is only worth having if it is complete and safe. Two tests carry
that weight:

* `test_credentials_never_reach_the_audit_log` — this table has no delete path
  by design, so a secret written into it is permanent. Redaction failing is
  strictly worse than not logging at all.
* `test_the_trail_survives_the_actor_being_deleted` — an audit trail that
  forgets who acted the moment they are offboarded is useless for the exact
  case it exists to serve.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, select

from app.core.audit import record
from app.models.audit import AuditLog
from app.models.user import User


async def _register(client, email: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "SuperSecret-123", "full_name": "Test User"},
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _user(db, email: str) -> User:
    return (await db.execute(select(User).where(User.email == email))).scalar_one()


async def _entries(db, action: str | None = None) -> list[AuditLog]:
    stmt = select(AuditLog)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    return list((await db.execute(stmt)).scalars().all())


# ------------------------------------------------------------------ recording


@pytest.mark.asyncio
async def test_an_entry_captures_actor_action_and_resource(db_session, client) -> None:
    await _register(client, "auditor@example.com")
    actor = await _user(db_session, "auditor@example.com")
    resource = uuid.uuid4()

    await record(
        db_session,
        actor=actor,
        action="thing.done",
        resource_type="thing",
        resource_id=resource,
        detail={"note": "hello"},
    )
    await db_session.commit()

    entries = await _entries(db_session, "thing.done")
    assert len(entries) == 1
    assert entries[0].actor_id == actor.id
    assert entries[0].actor_email == "auditor@example.com"
    assert entries[0].resource_id == resource
    assert entries[0].detail == {"note": "hello"}


@pytest.mark.asyncio
async def test_a_system_action_records_no_actor(db_session) -> None:
    """Attributing a scheduled job to a service account would invent an actor."""
    await record(db_session, action="system.pruned", resource_type="job")
    await db_session.commit()

    entry = (await _entries(db_session, "system.pruned"))[0]
    assert entry.actor_id is None
    assert entry.actor_email is None


@pytest.mark.asyncio
async def test_credentials_never_reach_the_audit_log(db_session) -> None:
    """The table has no delete path, so a leaked secret here is permanent."""
    await record(
        db_session,
        action="thing.done",
        resource_type="thing",
        detail={
            "password": "hunter2",
            "api_token": "sk-live-abc",
            "client_secret": "shh",
            "authorization": "Bearer xyz",
            "nested": {"private_key": "-----BEGIN", "safe": "keep me"},
            "harmless": "visible",
        },
    )
    await db_session.commit()

    detail = (await _entries(db_session, "thing.done"))[0].detail

    assert detail["password"] == "[redacted]"
    assert detail["api_token"] == "[redacted]"
    assert detail["client_secret"] == "[redacted]"
    assert detail["authorization"] == "[redacted]"
    assert detail["nested"]["private_key"] == "[redacted]", "nesting must not hide a secret"
    assert detail["nested"]["safe"] == "keep me"
    assert detail["harmless"] == "visible", "over-redaction would gut the record"


@pytest.mark.asyncio
async def test_the_trail_survives_the_actor_being_deleted(db_session, client) -> None:
    """Offboarding a user must not erase what they did.

    `actor_email` is denormalised precisely so the attribution outlives the
    user row. This asserts that surviving copy, which is the part the
    application controls.

    Note on coverage: the FK is declared ON DELETE SET NULL, but SQLite does
    not enforce foreign keys unless `PRAGMA foreign_keys=ON` is set, and this
    suite does not set it. So the SET NULL behaviour is *not* exercised here —
    only Postgres applies it. That is exactly why the email is denormalised
    rather than joined: the record must not depend on the FK doing anything.
    """
    await _register(client, "leaver@example.com")
    actor = await _user(db_session, "leaver@example.com")
    await record(db_session, actor=actor, action="thing.done", resource_type="thing")
    await db_session.commit()

    await db_session.execute(delete(User).where(User.id == actor.id))
    await db_session.commit()

    assert await _user_exists(db_session, "leaver@example.com") is False
    entry = (await _entries(db_session, "thing.done"))[0]
    assert entry.actor_email == "leaver@example.com", "attribution outlives the user row"


async def _user_exists(db, email: str) -> bool:
    return (
        await db.execute(select(User).where(User.email == email))
    ).scalar_one_or_none() is not None


@pytest.mark.asyncio
async def test_a_rolled_back_action_leaves_no_audit_entry(db_session) -> None:
    """The record rides the caller's transaction.

    An audit row for something that did not happen is as damaging as a missing
    row for something that did.
    """
    await record(db_session, action="thing.attempted", resource_type="thing")
    await db_session.rollback()

    assert await _entries(db_session, "thing.attempted") == []
