"""Phase 6 causal attribution — claims and claim->chunk causal edges.

* attribution_claims: assertions decomposed from the answer, with the span in
  the answer text and the measured support against the retrieved set.
* attribution_edges: per (claim, retrieved chunk) causal measurement —
  necessity (leave-one-out drop), sufficiency (alone), and the blended score.

Revision ID: 0008_attribution_claims
Revises: 0007_attribution
Create Date: 2026-08-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0008_attribution_claims"
down_revision: str | None = "0007_attribution"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "attribution_claims",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("attribution_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("claim_index", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("support_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column(
            "supported", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_attribution_claims_run_id", "attribution_claims", ["run_id"])

    op.create_table(
        "attribution_edges",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "claim_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("attribution_claims.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "retrieval_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("attribution_retrievals.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("causal_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("necessity", sa.Float(), nullable=False, server_default="0"),
        sa.Column("sufficiency", sa.Float(), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_attribution_edges_claim_id", "attribution_edges", ["claim_id"])
    op.create_index("ix_attribution_edges_retrieval_id", "attribution_edges", ["retrieval_id"])


def downgrade() -> None:
    op.drop_index("ix_attribution_edges_retrieval_id", table_name="attribution_edges")
    op.drop_index("ix_attribution_edges_claim_id", table_name="attribution_edges")
    op.drop_table("attribution_edges")

    op.drop_index("ix_attribution_claims_run_id", table_name="attribution_claims")
    op.drop_table("attribution_claims")
