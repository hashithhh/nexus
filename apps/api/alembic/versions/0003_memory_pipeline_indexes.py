"""Memory pipeline indexes.

Composite indexes so per-user retrieval stays fast at scale:
* (owner_id, memory_type) — type-filtered vector search candidate pruning.
* (owner_id, created_at)  — recency-ordered listing and decay scans.

Revision ID: 0003_memory_indexes
Revises: 0002_rag_pgvector
Create Date: 2026-07-04
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_memory_indexes"
down_revision: str | None = "0002_rag_pgvector"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_memories_owner_type", "memories", ["owner_id", "memory_type"])
    op.create_index("ix_memories_owner_created", "memories", ["owner_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_memories_owner_created", table_name="memories")
    op.drop_index("ix_memories_owner_type", table_name="memories")
