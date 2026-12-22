"""Archive retired data in place. Keep the original revision ID.

A database that already applied the earlier destructive migration has no
archive. In that case downgrade can only reconstruct the empty schema.
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0020_drop_memories"
down_revision = "0019_drop_turn_cost"
branch_labels = depends_on = None

VECTOR_DIMENSION = 384


def upgrade() -> None:
    op.rename_table("memories", "legacy_memories")


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT to_regclass('legacy_memories') IS NOT NULL")):
        op.rename_table("legacy_memories", "memories")
        return
    op.create_table(
        "memories",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("memory_type", sa.String(64), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("memory_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("embedding", sa.Text(), nullable=True),
        sa.Column("embedding_model", sa.String(255), nullable=True),
        sa.Column("embedding_dimension", sa.Integer(), nullable=True),
        sa.Column("last_accessed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"], ondelete="SET NULL", name="fk_memories_workspace"
        ),
    )
    op.execute(
        f"ALTER TABLE memories ALTER COLUMN embedding TYPE vector({VECTOR_DIMENSION}) "
        "USING embedding::vector"
    )
    op.create_index("ix_memories_owner_id", "memories", ["owner_id"])
    op.create_index("ix_memories_workspace_id", "memories", ["workspace_id"])
    op.create_index("ix_memories_owner_type", "memories", ["owner_id", "memory_type"])
    op.create_index("ix_memories_owner_created", "memories", ["owner_id", "created_at"])
    op.create_index(
        "ix_memories_metadata_gin", "memories", ["memory_metadata"], postgresql_using="gin"
    )
    op.create_index(
        "ix_memories_vector_hnsw",
        "memories",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
