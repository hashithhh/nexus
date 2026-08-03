"""Add missing server defaults for chat table timestamps.

Revision 0004 created ``created_at``/``updated_at`` as NOT NULL without a
server default, but the ORM models rely on ``server_default=func.now()`` and
omit the columns on INSERT — so every chat session/message insert failed with
NotNullViolation on Postgres (surfaced as 404 "Session not found").

Revision ID: 0005_chat_timestamp_defaults
Revises: 0004_chat_sessions
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0005_chat_timestamp_defaults"
down_revision: str | None = "0004_chat_sessions"
branch_labels = None
depends_on = None

_TABLES = ("chat_sessions", "chat_messages")


def upgrade() -> None:
    # batch_alter_table so the migration also runs on SQLite dev databases.
    for table in _TABLES:
        with op.batch_alter_table(table) as batch:
            for column in ("created_at", "updated_at"):
                batch.alter_column(
                    column,
                    existing_type=sa.DateTime(timezone=True),
                    existing_nullable=False,
                    server_default=sa.text("(CURRENT_TIMESTAMP)"),
                )


def downgrade() -> None:
    for table in _TABLES:
        with op.batch_alter_table(table) as batch:
            for column in ("created_at", "updated_at"):
                batch.alter_column(
                    column,
                    existing_type=sa.DateTime(timezone=True),
                    existing_nullable=False,
                    server_default=None,
                )
