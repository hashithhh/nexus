"""Plugin registry models — Phase 8, per ADR-0006.

Three tables, and the distinctions between them are the whole design:

``plugins``
    Identity. What a plugin *is*, independent of any released code.

``plugin_versions``
    Immutable releases. A version is identified by ``artifact_digest``, not by
    its semver string — changing the artifact is a new version, never an edit
    of an existing one. This is what makes "install v1.3" a durable statement
    rather than a moving target.

``plugin_installations``
    What a workspace actually granted. Kept separate from the version's
    declared manifest on purpose: the registry records what a plugin *asks*
    for, the installation records what it was *given*. A plugin that later
    requests more capability does not silently receive it.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.db.base import Base, TimestampMixin
from app.db.types import GUID


class PluginRuntime(str, enum.Enum):
    """Where a plugin's code executes. See ADR-0005."""

    #: Sandboxed WASM — the default for third-party code.
    WASM = "wasm"
    #: Somebody else's HTTP service, isolated by the network.
    REMOTE = "remote"
    #: First-party only. Never used for untrusted code.
    IN_PROCESS = "in_process"


class PluginStatus(str, enum.Enum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    LISTED = "listed"
    #: Withdrawn from listing; existing installations keep working.
    DELISTED = "delisted"


class Plugin(Base, TimestampMixin):
    """A plugin's identity, independent of any particular release."""

    __tablename__ = "plugins"

    # Globally unique with no author namespace: ADR-0006 chose a curated
    # registry, and namespacing is what an *open* one needs. Deferred rather
    # than built speculatively.
    slug: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    author_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    runtime: Mapped[PluginRuntime] = mapped_column(
        String(16), nullable=False, default=PluginRuntime.WASM
    )
    status: Mapped[PluginStatus] = mapped_column(
        String(24), nullable=False, default=PluginStatus.DRAFT, index=True
    )

    versions: Mapped[list[PluginVersion]] = relationship(
        back_populates="plugin", cascade="all, delete-orphan", passive_deletes=True
    )


class PluginVersion(Base, TimestampMixin):
    """One immutable release of a plugin."""

    __tablename__ = "plugin_versions"

    plugin_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("plugins.id", ondelete="CASCADE"), nullable=False, index=True
    )
    semver: Mapped[str] = mapped_column(String(32), nullable=False)
    # The identity of what actually runs. For WASM this is the module hash; for
    # remote plugins, the hash of the endpoint descriptor. Two versions can
    # never share a digest without being the same code.
    artifact_digest: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # For remote plugins: where to call. Null for wasm/in-process.
    endpoint_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # Declared capability requests — what the plugin asks for, not what it got.
    capability_manifest: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False, default=dict
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Withdrawn without deleting, so existing installs can be identified and
    # warned rather than breaking the moment a bad version is pulled.
    yanked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    yanked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    plugin: Mapped[Plugin] = relationship(back_populates="versions")

    __table_args__ = (
        UniqueConstraint("plugin_id", "semver", name="uq_plugin_versions_plugin_semver"),
    )

    @property
    def is_yanked(self) -> bool:
        return self.yanked_at is not None


class PluginInstallation(Base, TimestampMixin):
    """A workspace's pinned install, with the capabilities it actually granted."""

    __tablename__ = "plugin_installations"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    plugin_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("plugins.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Pinned to an exact version. No auto-update: adopting a new release is an
    # explicit act, so one compromised author cannot reach every installation.
    version_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("plugin_versions.id", ondelete="RESTRICT"), nullable=False
    )
    # What this workspace granted — a subset of what the version requested.
    granted_capabilities: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False, default=dict
    )
    installed_by: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (
        # One install per plugin per workspace; upgrading repoints version_id
        # rather than creating a second row.
        UniqueConstraint("workspace_id", "plugin_id", name="uq_plugin_installations_ws_plugin"),
        Index("ix_plugin_installations_ws_enabled", "workspace_id", "enabled"),
    )
