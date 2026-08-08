"""Recording auditable actions — Phase 9.

One entry point, :func:`record`, used by every route that changes
security-relevant state. Centralised so the redaction rule below has one home:
scattered ``db.add(AuditLog(...))`` calls would each be a chance to write a
secret into a permanent, deliberately-immutable table.

Unlike the cache and rate limiter, this does **not** fail open. An audit write
that silently vanishes leaves a gap exactly where an attacker would want one,
and a gap is indistinguishable from "nothing happened". The row is written in
the caller's transaction, so if the action commits, its audit record commits
with it — and if the audit write fails, the action fails too. That coupling is
the point: an unrecordable action should not happen.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditLog
from app.models.user import User

# Substrings that must never reach a permanent table. Matched on key names
# rather than values: a denylist of value *patterns* would need to be
# exhaustive, whereas callers naming a field "token" is reliable.
_REDACT_KEYS = ("password", "token", "secret", "key", "authorization", "credential")
_REDACTED = "[redacted]"


def _redact(detail: dict[str, Any]) -> dict[str, Any]:
    """Strip anything whose key suggests it carries a credential.

    Conservative by design: over-redacting costs a reviewer some context,
    under-redacting writes a secret into a table with no delete path.
    """
    clean: dict[str, Any] = {}
    for key, value in detail.items():
        lowered = str(key).lower()
        if any(marker in lowered for marker in _REDACT_KEYS):
            clean[key] = _REDACTED
        elif isinstance(value, dict):
            clean[key] = _redact(value)
        else:
            clean[key] = value
    return clean


async def record(
    db: AsyncSession,
    *,
    action: str,
    resource_type: str,
    actor: User | None = None,
    resource_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
    detail: dict[str, Any] | None = None,
) -> AuditLog:
    """Append an audit entry to the caller's transaction.

    Does not commit. The caller's commit carries it, so the record and the
    action it describes land together or not at all.
    """
    entry = AuditLog(
        actor_id=actor.id if actor else None,
        # Denormalised deliberately: the FK is SET NULL on user deletion, and
        # an audit trail that forgets who acted the moment they are offboarded
        # is useless for the case it exists to serve.
        actor_email=actor.email if actor else None,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        workspace_id=workspace_id,
        detail=_redact(detail or {}),
        created_at=datetime.now(UTC),
    )
    db.add(entry)
    return entry
