"""Preserve historical cost estimates outside the active application model."""

import sqlalchemy as sa

from alembic import op

revision = "0019_drop_turn_cost"
down_revision = "0018_drop_recalibration"
branch_labels = depends_on = None


def upgrade() -> None:
    op.alter_column("turn_usage", "estimated_usd", new_column_name="legacy_estimated_usd")


def downgrade() -> None:
    if any(
        c["name"] == "legacy_estimated_usd"
        for c in sa.inspect(op.get_bind()).get_columns("turn_usage")
    ):
        op.alter_column("turn_usage", "legacy_estimated_usd", new_column_name="estimated_usd")
        return
    op.add_column("turn_usage", sa.Column("estimated_usd", sa.Float()))
