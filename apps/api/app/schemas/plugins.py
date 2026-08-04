"""Plugin registry API schemas — Phase 8, per ADR-0006."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.plugin import PluginRuntime, PluginStatus


class PluginCreate(BaseModel):
    slug: str = Field(min_length=2, max_length=128, pattern=r"^[a-z0-9][a-z0-9-]*$")
    name: str = Field(min_length=1, max_length=256)
    description: str | None = Field(default=None, max_length=4000)
    runtime: PluginRuntime = PluginRuntime.WASM


class PluginRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    name: str
    description: str | None = None
    author_id: uuid.UUID
    runtime: PluginRuntime
    status: PluginStatus
    created_at: datetime


class VersionPublish(BaseModel):
    """A new immutable release.

    ``artifact_digest`` is the identity of what runs — a changed artifact is a
    new version, never an edit of an existing one.
    """

    semver: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    artifact_digest: str = Field(min_length=64, max_length=64, pattern=r"^[a-f0-9]{64}$")
    endpoint_url: str | None = Field(default=None, max_length=1024)
    capability_manifest: dict = Field(default_factory=dict)


class VersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    plugin_id: uuid.UUID
    semver: str
    artifact_digest: str
    endpoint_url: str | None = None
    capability_manifest: dict = Field(default_factory=dict)
    published_at: datetime | None = None
    yanked_at: datetime | None = None
    yanked_reason: str | None = None


class YankRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class InstallRequest(BaseModel):
    """Install or upgrade, with the capabilities the workspace is granting.

    ``granted_capabilities`` is what the workspace approves — never assumed to
    equal what the version requested. Omitted means "grant exactly what this
    version asks for", which is the common case for a first install where the
    consent prompt showed the full manifest.
    """

    version_id: uuid.UUID
    granted_capabilities: dict | None = None


class InstallationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    plugin_id: uuid.UUID
    version_id: uuid.UUID
    granted_capabilities: dict = Field(default_factory=dict)
    enabled: bool
    created_at: datetime


class UpgradePreview(BaseModel):
    """What adopting a version would require beyond the current grant.

    ``escalates`` true means a human must re-consent before the upgrade can
    proceed — the single control between one compromised author account and
    every installation.
    """

    from_version_id: uuid.UUID
    to_version_id: uuid.UUID
    escalates: bool
    added_capabilities: list[str] = Field(default_factory=list)
