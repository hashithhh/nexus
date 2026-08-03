"""Phase 6 causal attribution — runs and retrieved-chunk snapshots.

* attribution_runs: one measurement per agent turn, anchored by message_id.
* attribution_retrievals: the retrieved-chunk snapshot + retrieval features
  (vector/keyword/hybrid scores) captured off the request path.

Revision ID: 0007_attribution
Revises: 0006_workspaces
Create Date: 2026-08-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0007_attribution"
down_revision: str | None = "0006_workspaces"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "attribution_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("route", sa.String(16), nullable=False, server_default="both"),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "run_metadata",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_attribution_runs_message_id", "attribution_runs", ["message_id"])
    op.create_index("ix_attribution_runs_user_id", "attribution_runs", ["user_id"])
    op.create_index("ix_attribution_runs_status", "attribution_runs", ["status"])

    op.create_table(
        "attribution_retrievals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("attribution_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("chunk_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source", sa.String(16), nullable=False, server_default="document"),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("vector_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("keyword_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("hybrid_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("document_title", sa.String(512), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_attribution_retrievals_run_id", "attribution_retrievals", ["run_id"])
    op.create_index("ix_attribution_retrievals_chunk_id", "attribution_retrievals", ["chunk_id"])
    op.create_index(
        "ix_attribution_retrievals_document_id", "attribution_retrievals", ["document_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_attribution_retrievals_document_id", table_name="attribution_retrievals")
    op.drop_index("ix_attribution_retrievals_chunk_id", table_name="attribution_retrievals")
    op.drop_index("ix_attribution_retrievals_run_id", table_name="attribution_retrievals")
    op.drop_table("attribution_retrievals")

    op.drop_index("ix_attribution_runs_status", table_name="attribution_runs")
    op.drop_index("ix_attribution_runs_user_id", table_name="attribution_runs")
    op.drop_index("ix_attribution_runs_message_id", table_name="attribution_runs")
    op.drop_table("attribution_runs")
