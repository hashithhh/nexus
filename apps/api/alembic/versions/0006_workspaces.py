"""Workspaces, membership, and workspace scoping for sessions/memories.

* workspaces: named team containers with soft delete.
* workspace_members: per-workspace RBAC (owner/admin/member/viewer).
* chat_sessions.workspace_id / memories.workspace_id: non-null marks the
  row as shared with that workspace.

Revision ID: 0006_workspaces
Revises: 0005_chat_timestamp_defaults
Create Date: 2026-07-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0006_workspaces"
down_revision: str | None = "0005_chat_timestamp_defaults"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

workspace_role = sa.Enum(
    "owner", "admin", "member", "viewer", name="workspace_role"
)


def upgrade() -> None:
    op.create_table(
        "workspaces",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_workspaces_owner_id", "workspaces", ["owner_id"])
    op.create_index("ix_workspaces_deleted_at", "workspaces", ["deleted_at"])

    op.create_table(
        "workspace_members",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "role", workspace_role, nullable=False, server_default="member"
        ),
        sa.Column(
            "invited_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("workspace_id", "user_id", name="uq_workspace_member"),
    )
    op.create_index("ix_workspace_members_workspace_id", "workspace_members", ["workspace_id"])
    op.create_index("ix_workspace_members_user_id", "workspace_members", ["user_id"])
    op.create_index(
        "ix_workspace_members_user_ws", "workspace_members", ["user_id", "workspace_id"]
    )

    with op.batch_alter_table("chat_sessions") as batch:
        batch.add_column(sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=True))
        batch.create_foreign_key(
            "fk_chat_sessions_workspace",
            "workspaces",
            ["workspace_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_index("ix_chat_sessions_workspace_id", "chat_sessions", ["workspace_id"])

    with op.batch_alter_table("memories") as batch:
        batch.add_column(sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=True))
        batch.create_foreign_key(
            "fk_memories_workspace",
            "workspaces",
            ["workspace_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_index("ix_memories_workspace_id", "memories", ["workspace_id"])


def downgrade() -> None:
    op.drop_index("ix_memories_workspace_id", table_name="memories")
    with op.batch_alter_table("memories") as batch:
        batch.drop_constraint("fk_memories_workspace", type_="foreignkey")
        batch.drop_column("workspace_id")

    op.drop_index("ix_chat_sessions_workspace_id", table_name="chat_sessions")
    with op.batch_alter_table("chat_sessions") as batch:
        batch.drop_constraint("fk_chat_sessions_workspace", type_="foreignkey")
        batch.drop_column("workspace_id")

    op.drop_index("ix_workspace_members_user_ws", table_name="workspace_members")
    op.drop_index("ix_workspace_members_user_id", table_name="workspace_members")
    op.drop_index("ix_workspace_members_workspace_id", table_name="workspace_members")
    op.drop_table("workspace_members")

    op.drop_index("ix_workspaces_deleted_at", table_name="workspaces")
    op.drop_index("ix_workspaces_owner_id", table_name="workspaces")
    op.drop_table("workspaces")
    workspace_role.drop(op.get_bind(), checkfirst=True)
