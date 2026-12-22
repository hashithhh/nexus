"""Per-account daily turn reservations and provider usage."""

import sqlalchemy as sa

from alembic import op

revision = "0016_usage"
down_revision = "0015_jobs"
branch_labels = depends_on = None


def upgrade() -> None:
    op.create_table(
        "turn_usage",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("calls", sa.Integer(), nullable=False),
        sa.Column("tokens", sa.Integer(), nullable=False),
        sa.Column("estimated_usd", sa.Float()),
        sa.Column("duration_ms", sa.Integer()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_turn_owner_created", "turn_usage", ["owner_id", "created_at"])


def downgrade() -> None:
    op.drop_table("turn_usage")
