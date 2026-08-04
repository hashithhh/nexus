"""Phase 8 — plugin registry (ADR-0006).

Three tables whose separation is the design:

* plugins — identity, independent of released code
* plugin_versions — immutable releases keyed by artifact_digest
* plugin_installations — what a workspace actually granted, which is not the
  same thing as what the version requested

Revision ID: 0011_plugin_registry
Revises: 0010_chat_message_server_id
Create Date: 2026-08-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0011_plugin_registry"
down_revision: str | None = "0010_chat_message_server_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "plugins",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        # No author namespace: ADR-0006 chose a curated registry, and
        # namespacing is what an open one needs. Deferred, not forgotten.
        sa.Column("slug", sa.String(128), nullable=False, unique=True),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "author_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("runtime", sa.String(16), nullable=False, server_default="wasm"),
        sa.Column("status", sa.String(24), nullable=False, server_default="draft"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_plugins_slug", "plugins", ["slug"], unique=True)
    op.create_index("ix_plugins_author_id", "plugins", ["author_id"])
    op.create_index("ix_plugins_status", "plugins", ["status"])

    op.create_table(
        "plugin_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "plugin_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("plugins.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("semver", sa.String(32), nullable=False),
        # The identity of what actually runs. A changed artifact is a new
        # version, never an edit — this is what makes a pinned install durable.
        sa.Column("artifact_digest", sa.String(64), nullable=False),
        sa.Column("endpoint_url", sa.String(1024), nullable=True),
        sa.Column(
            "capability_manifest",
            postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite"),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        # Withdraw without deleting, so existing installs can be found and
        # warned rather than breaking the moment a bad version is pulled.
        sa.Column("yanked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("yanked_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("plugin_id", "semver", name="uq_plugin_versions_plugin_semver"),
    )
    op.create_index("ix_plugin_versions_plugin_id", "plugin_versions", ["plugin_id"])
    op.create_index("ix_plugin_versions_artifact_digest", "plugin_versions", ["artifact_digest"])

    op.create_table(
        "plugin_installations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "plugin_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("plugins.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # RESTRICT, not CASCADE: deleting a version out from under a live
        # installation would leave it pointing at nothing. Yank instead.
        sa.Column(
            "version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("plugin_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "granted_capabilities",
            postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite"),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "installed_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("workspace_id", "plugin_id", name="uq_plugin_installations_ws_plugin"),
    )
    op.create_index(
        "ix_plugin_installations_workspace_id", "plugin_installations", ["workspace_id"]
    )
    op.create_index("ix_plugin_installations_plugin_id", "plugin_installations", ["plugin_id"])
    op.create_index(
        "ix_plugin_installations_ws_enabled", "plugin_installations", ["workspace_id", "enabled"]
    )


def downgrade() -> None:
    op.drop_index("ix_plugin_installations_ws_enabled", table_name="plugin_installations")
    op.drop_index("ix_plugin_installations_plugin_id", table_name="plugin_installations")
    op.drop_index("ix_plugin_installations_workspace_id", table_name="plugin_installations")
    op.drop_table("plugin_installations")

    op.drop_index("ix_plugin_versions_artifact_digest", table_name="plugin_versions")
    op.drop_index("ix_plugin_versions_plugin_id", table_name="plugin_versions")
    op.drop_table("plugin_versions")

    op.drop_index("ix_plugins_status", table_name="plugins")
    op.drop_index("ix_plugins_author_id", table_name="plugins")
    op.drop_index("ix_plugins_slug", table_name="plugins")
    op.drop_table("plugins")
