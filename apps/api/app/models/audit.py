"""Audit log — Phase 9.

Records security-relevant state changes: who did what, to which resource,
when. Distinct from application logging, which is for operators debugging the
system. This is for answering "who changed that, and when" six months later,
when the person who did it has left and the logs have rotated.

Currently has no production call sites: the plugin registry was its only
caller and was removed. The table and helper are kept because the next
security-relevant surface (workspace membership and role changes) needs
exactly this, and rebuilding it would reproduce the same decisions.

Three properties follow from that purpose:

**Append-only.** No update path, no delete path. An audit log that can be
edited by the same system it audits is a record of what someone was willing to
leave behind, not of what happened.

**Actor is nullable.** Some auditable actions have no user behind them — a
scheduled job, a system migration. Recording those as belonging to nobody is
honest; attributing them to a service account invents an actor.

**Detail is free-form JSON.** The interesting part of an event varies per
action, and a fixed column set would either be mostly null or force meaning
into the wrong field. What must never go in it: secrets, tokens, or full
request bodies.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.db.base import Base
from app.db.types import GUID


class AuditLog(Base):
    """One recorded security-relevant action.

    Deliberately does not use TimestampMixin: an audit row has no meaningful
    ``updated_at``, because it is never updated.
    """

    __tablename__ = "audit_log"

    # Declared here rather than inherited: TimestampMixin supplies `id` but
    # also `updated_at`, which is meaningless on a row that is never updated
    # and would invite someone to update one.
    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)

    # Null for system-initiated actions. See the module docstring.
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Kept even when the user row is deleted: the action still happened, and
    # losing the record because the actor left is exactly the failure an audit
    # log exists to prevent.
    actor_email: Mapped[str | None] = mapped_column(String(255), nullable=True)

    #: Dotted verb, e.g. "workspace.member.role_changed".
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    # Scopes an event to a workspace where one applies, so a workspace admin
    # can be shown their own audit trail without seeing everyone else's.
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)

    detail: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False, default=dict
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )

    __table_args__ = (
        # The two queries this table exists to answer: "what happened in this
        # workspace" and "what did this actor do".
        Index("ix_audit_log_workspace_created", "workspace_id", "created_at"),
        Index("ix_audit_log_actor_created", "actor_id", "created_at"),
    )
