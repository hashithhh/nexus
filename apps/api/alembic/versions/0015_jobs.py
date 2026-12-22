"""Leased ingestion and evidence jobs."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0015_jobs"
down_revision = "0014_message_flags"
branch_labels = depends_on = None


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("fingerprint", sa.String(64)),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("request_key", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column(
            "available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("lease", sa.Uuid()),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("attribution_runs.id", ondelete="CASCADE")),
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.id", ondelete="SET NULL")),
        sa.Column("payload", sa.JSON().with_variant(postgresql.JSONB(), "postgresql")),
        sa.Column("error_code", sa.String(80)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("owner_id", "kind", "request_key", name="uq_job_request"),
    )
    op.create_index("ix_job_ready", "jobs", ["state", "available_at", "id"])
    op.create_index("ix_job_owner", "jobs", ["owner_id", "created_at"])


def downgrade() -> None:
    op.drop_table("jobs")
