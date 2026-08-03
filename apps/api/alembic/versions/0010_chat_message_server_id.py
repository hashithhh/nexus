"""Phase 6 — join stored chat turns to their attribution measurement.

`chat_messages.id` is client-generated (the web client is offline-first), so it
cannot address the attribution tables, which are keyed by the server's turn id
from the SSE envelope. This column carries that id.

Nullable with no backfill on purpose: user turns never have one, and history
written before Phase 6 has no measurement to point at.

Revision ID: 0010_chat_message_server_id
Revises: 0009_retrieval_recalibration
Create Date: 2026-08-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0010_chat_message_server_id"
down_revision: str | None = "0009_retrieval_recalibration"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "chat_messages",
        sa.Column("server_message_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index(
        "ix_chat_messages_server_message_id",
        "chat_messages",
        ["server_message_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_chat_messages_server_message_id", table_name="chat_messages")
    op.drop_column("chat_messages", "server_message_id")
