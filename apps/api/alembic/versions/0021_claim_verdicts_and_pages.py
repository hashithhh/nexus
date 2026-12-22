"""Store a verdict and its evidence for each claim, and PDF pages for passages."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0021_claim_verdicts"
down_revision = "0020_drop_memories"
branch_labels = depends_on = None


def upgrade() -> None:
    op.add_column("attribution_retrievals", sa.Column("page_start", sa.Integer(), nullable=True))
    op.add_column("attribution_retrievals", sa.Column("page_end", sa.Integer(), nullable=True))
    op.add_column("attribution_retrievals", sa.Column("heading", sa.String(120), nullable=True))
    op.add_column(
        "attribution_claims",
        sa.Column("verdict", sa.String(16), nullable=False, server_default="not_found"),
    )
    op.add_column(
        "attribution_claims",
        sa.Column("checked_by", sa.String(16), nullable=False, server_default="lexical"),
    )
    op.add_column("attribution_claims", sa.Column("confidence", sa.Float(), nullable=True))
    op.add_column("attribution_claims", sa.Column("evidence", sa.Text(), nullable=True))
    op.add_column(
        "attribution_claims",
        sa.Column(
            "evidence_retrieval_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("attribution_retrievals.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    # Deleting a passage looks up the claims that quote it.
    op.create_index(
        "ix_attribution_claims_evidence_retrieval_id",
        "attribution_claims",
        ["evidence_retrieval_id"],
    )
    op.execute("UPDATE attribution_claims SET verdict = 'supported' WHERE supported")


def downgrade() -> None:
    op.drop_index("ix_attribution_claims_evidence_retrieval_id", "attribution_claims")
    for column in ("evidence_retrieval_id", "evidence", "confidence", "checked_by", "verdict"):
        op.drop_column("attribution_claims", column)
    for column in ("heading", "page_end", "page_start"):
        op.drop_column("attribution_retrievals", column)
