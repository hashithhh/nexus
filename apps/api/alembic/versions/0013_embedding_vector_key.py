"""Lodestone backend: give each chunk embedding a 64-bit key.

Lodestone (VECTOR_BACKEND=lodestone) identifies vectors by unsigned 64-bit
integers, and its search returns only those ids. This column maps a hit back
to its embedding row. The value is derived from chunk_id
(rag/vector_backend.py::vector_key), so it can be recomputed for old rows by
scripts/sync_lodestone.py; nullable with no backfill here because pgvector
deployments never read it.

Revision ID: 0013_embedding_vector_key
Revises: 0012_audit_log
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0013_embedding_vector_key"
down_revision: str | None = "0012_audit_log"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("embeddings", sa.Column("vector_key", sa.BigInteger(), nullable=True))
    op.create_index("ix_embeddings_vector_key", "embeddings", ["vector_key"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_embeddings_vector_key", table_name="embeddings")
    op.drop_column("embeddings", "vector_key")
