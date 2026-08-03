"""Phase 6 — learned retrieval ranking state.

* retrieval_weight_sets: versioned feature weights fit from measured causal
  outcomes; exactly one row is active at a time.
* retrieval_document_priors: per-document usefulness, shrunk toward the global
  contribution rate.

Revision ID: 0009_retrieval_recalibration
Revises: 0008_attribution_claims
Create Date: 2026-08-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0009_retrieval_recalibration"
down_revision: str | None = "0008_attribution_claims"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "retrieval_weight_sets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("w_vector", sa.Float(), nullable=False, server_default="0"),
        sa.Column("w_keyword", sa.Float(), nullable=False, server_default="0"),
        sa.Column("w_hybrid", sa.Float(), nullable=False, server_default="0"),
        sa.Column("w_rank", sa.Float(), nullable=False, server_default="0"),
        sa.Column("w_prior", sa.Float(), nullable=False, server_default="0"),
        sa.Column("bias", sa.Float(), nullable=False, server_default="0"),
        sa.Column("trained_on_samples", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("positive_samples", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("log_loss", sa.Float(), nullable=False, server_default="0"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("trained_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_retrieval_weight_sets_version", "retrieval_weight_sets", ["version"])
    op.create_index("ix_retrieval_weight_sets_active", "retrieval_weight_sets", ["active"])

    op.create_table(
        "retrieval_document_priors",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("usefulness", sa.Float(), nullable=False, server_default="0"),
        sa.Column("sample_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("contributed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "ix_retrieval_document_priors_document_id",
        "retrieval_document_priors",
        ["document_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_retrieval_document_priors_document_id", table_name="retrieval_document_priors"
    )
    op.drop_table("retrieval_document_priors")

    op.drop_index("ix_retrieval_weight_sets_active", table_name="retrieval_weight_sets")
    op.drop_index("ix_retrieval_weight_sets_version", table_name="retrieval_weight_sets")
    op.drop_table("retrieval_weight_sets")
