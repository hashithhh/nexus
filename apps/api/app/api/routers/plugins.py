"""Plugin registry — publish, review, install, upgrade, yank (ADR-0006).

Three authorization levels, and the split is the point:

* **Authors** create plugins and publish versions. They cannot list their own
  plugin — that is review's job, and self-listing would make curation a
  formality.
* **Admins** review. Curated-first, per ADR-0006.
* **Workspace admins** install into their workspace, and only they can approve
  a capability escalation.

The rule that carries the security weight is in :func:`install_plugin`: a
grant may never exceed what the version requested, and adopting a version that
wants more than the current grant requires explicit re-consent. That is what
stands between one compromised author account and every installation.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, RequireAdmin, require_workspace_role
from app.core import audit
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.db.session import get_db
from app.models.plugin import (
    Plugin,
    PluginInstallation,
    PluginRuntime,
    PluginStatus,
    PluginVersion,
)
from app.models.user import User
from app.models.workspace import WorkspaceMember, WorkspaceRole
from app.plugins import manifest as caps
from app.schemas.common import Message
from app.schemas.plugins import (
    InstallationRead,
    InstallRequest,
    PluginCreate,
    PluginRead,
    UpgradePreview,
    VersionPublish,
    VersionRead,
    YankRequest,
)

router = APIRouter(prefix="/plugins", tags=["plugins"])


def _parse_or_422(raw: dict | None) -> caps.Capabilities:
    try:
        return caps.parse(raw)
    except caps.ManifestError as exc:
        raise ValidationError(str(exc)) from exc


async def _load_plugin(db: AsyncSession, plugin_id: uuid.UUID) -> Plugin:
    plugin = await db.get(Plugin, plugin_id)
    if plugin is None:
        raise NotFoundError("Plugin not found", plugin_id=str(plugin_id))
    return plugin


# ------------------------------------------------------------------ authoring


@router.post("", response_model=PluginRead, status_code=status.HTTP_201_CREATED)
async def create_plugin(
    payload: PluginCreate,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> PluginRead:
    """Register a plugin. Starts as a draft — listing requires review."""
    existing = (
        await db.execute(select(Plugin).where(Plugin.slug == payload.slug))
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("That slug is taken", slug=payload.slug)

    plugin = Plugin(
        slug=payload.slug,
        name=payload.name,
        description=payload.description,
        author_id=current_user.id,
        runtime=payload.runtime,
        status=PluginStatus.DRAFT,
    )
    db.add(plugin)
    await db.flush()
    await db.commit()
    return PluginRead.model_validate(plugin)


@router.post(
    "/{plugin_id}/versions", response_model=VersionRead, status_code=status.HTTP_201_CREATED
)
async def publish_version(
    plugin_id: uuid.UUID,
    payload: VersionPublish,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> VersionRead:
    """Publish an immutable release.

    The manifest is validated here rather than at install time so a malformed
    one is the author's problem, caught once, instead of every installing
    workspace's problem.
    """
    plugin = await _load_plugin(db, plugin_id)
    if plugin.author_id != current_user.id:
        # Not 403: a non-author has no business learning this plugin exists
        # by id, so absence and forbidden read the same.
        raise NotFoundError("Plugin not found", plugin_id=str(plugin_id))

    requested = _parse_or_422(payload.capability_manifest)

    # Compared as an enum member, not via `.value`: the column is a String, so
    # SQLAlchemy hands back a plain str. PluginRuntime subclasses str, which
    # makes this comparison correct either way.
    if plugin.runtime == PluginRuntime.REMOTE and not payload.endpoint_url:
        raise ValidationError("A remote plugin version needs an endpoint_url")

    clash = (
        await db.execute(
            select(PluginVersion).where(
                PluginVersion.plugin_id == plugin_id,
                PluginVersion.semver == payload.semver,
            )
        )
    ).scalar_one_or_none()
    if clash is not None:
        # Versions are immutable. Re-publishing a semver would silently change
        # what an existing pinned install resolves to.
        raise ConflictError("That version already exists", semver=payload.semver)

    version = PluginVersion(
        plugin_id=plugin_id,
        semver=payload.semver,
        artifact_digest=payload.artifact_digest,
        endpoint_url=payload.endpoint_url,
        # Stored normalised, so a grant comparison never depends on how the
        # author happened to format their manifest.
        capability_manifest=requested.to_dict(),
        published_at=datetime.now(UTC),
    )
    db.add(version)
    await db.flush()
    await db.commit()
    return VersionRead.model_validate(version)


# -------------------------------------------------------------------- reading


@router.get("", response_model=list[PluginRead])
async def list_plugins(
    _user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> list[PluginRead]:
    """Listed plugins only. Drafts and delisted ones are not discoverable."""
    rows = (
        (
            await db.execute(
                select(Plugin).where(Plugin.status == PluginStatus.LISTED).order_by(Plugin.slug)
            )
        )
        .scalars()
        .all()
    )
    return [PluginRead.model_validate(row) for row in rows]


@router.get("/{plugin_id}/versions", response_model=list[VersionRead])
async def list_versions(
    plugin_id: uuid.UUID,
    _user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> list[VersionRead]:
    """Every version, yanked ones included.

    Yanked versions stay visible on purpose: a workspace running one needs to
    see *why* it was pulled, which hiding it would prevent.
    """
    await _load_plugin(db, plugin_id)
    rows = (
        (
            await db.execute(
                select(PluginVersion)
                .where(PluginVersion.plugin_id == plugin_id)
                .order_by(PluginVersion.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [VersionRead.model_validate(row) for row in rows]


# --------------------------------------------------------------------- review


@router.post("/{plugin_id}/review", response_model=PluginRead)
async def review_plugin(
    plugin_id: uuid.UUID,
    approve: bool = True,
    _admin: User = RequireAdmin,
    db: AsyncSession = Depends(get_db),
) -> PluginRead:
    """List or delist a plugin. Curated-first, per ADR-0006.

    Delisting removes it from discovery but does not touch installations —
    revoking those is a separate, louder action.
    """
    plugin = await _load_plugin(db, plugin_id)
    plugin.status = PluginStatus.LISTED if approve else PluginStatus.DELISTED
    await audit.record(
        db,
        actor=_admin,
        action="plugin.listed" if approve else "plugin.delisted",
        resource_type="plugin",
        resource_id=plugin.id,
        detail={"slug": plugin.slug},
    )
    await db.flush()
    await db.commit()
    return PluginRead.model_validate(plugin)


@router.post("/versions/{version_id}/yank", response_model=VersionRead)
async def yank_version(
    version_id: uuid.UUID,
    payload: YankRequest,
    _admin: User = RequireAdmin,
    db: AsyncSession = Depends(get_db),
) -> VersionRead:
    """Withdraw a version without deleting it.

    Existing installs keep working — breaking them on the spot would punish
    workspaces for an author's mistake. They become identifiable and warnable
    instead, which is what the reason field is for.
    """
    version = await db.get(PluginVersion, version_id)
    if version is None:
        raise NotFoundError("Version not found", version_id=str(version_id))
    version.yanked_at = datetime.now(UTC)
    version.yanked_reason = payload.reason
    await audit.record(
        db,
        actor=_admin,
        action="plugin.version.yanked",
        resource_type="plugin_version",
        resource_id=version.id,
        detail={"semver": version.semver, "reason": payload.reason},
    )
    await db.flush()
    await db.commit()
    return VersionRead.model_validate(version)


# --------------------------------------------------------------- installation


@router.post(
    "/workspaces/{workspace_id}/installations",
    response_model=InstallationRead,
    status_code=status.HTTP_201_CREATED,
)
async def install_plugin(
    workspace_id: uuid.UUID,
    payload: InstallRequest,
    member: WorkspaceMember = Depends(require_workspace_role(WorkspaceRole.ADMIN)),
    # WorkspaceMember carries only user_id, not a user relationship — and
    # lazy-loading one under asyncio would raise. FastAPI caches
    # get_current_user per request, so this reuses the resolution the
    # role check already performed rather than hitting the DB again.
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> InstallationRead:
    """Install or upgrade a plugin in a workspace.

    Two rules do the security work here:

    1. A grant may never exceed what the version requested. Otherwise a
       workspace admin could hand a plugin capabilities its own manifest never
       declared, and the manifest would stop being a meaningful contract.
    2. Upgrading to a version that wants more than the current grant requires
       the new capabilities to be passed explicitly. Silence is not consent —
       without this, adopting v1.4 of a compromised plugin quietly extends its
       reach beyond what anyone approved.
    """
    version = await db.get(PluginVersion, payload.version_id)
    if version is None:
        raise NotFoundError("Version not found", version_id=str(payload.version_id))
    if version.is_yanked:
        raise ValidationError("That version has been withdrawn", reason=version.yanked_reason or "")

    plugin = await _load_plugin(db, version.plugin_id)
    if plugin.status != PluginStatus.LISTED:
        raise ValidationError("That plugin is not available for installation")

    requested = _parse_or_422(version.capability_manifest)
    granting = (
        _parse_or_422(payload.granted_capabilities)
        if payload.granted_capabilities is not None
        else requested
    )

    if not caps.is_subset(granting, requested):
        raise ValidationError(
            "Cannot grant capabilities the version did not request",
            extra=caps.diff(requested, granting),
        )

    existing = (
        await db.execute(
            select(PluginInstallation).where(
                PluginInstallation.workspace_id == workspace_id,
                PluginInstallation.plugin_id == plugin.id,
            )
        )
    ).scalar_one_or_none()

    if existing is None:
        installation = PluginInstallation(
            workspace_id=workspace_id,
            plugin_id=plugin.id,
            version_id=version.id,
            granted_capabilities=granting.to_dict(),
            installed_by=member.user_id,
        )
        db.add(installation)
    else:
        current = _parse_or_422(existing.granted_capabilities)
        # The consent gate. An upgrade needing more than the standing grant is
        # only allowed when the caller named the new capabilities explicitly.
        if caps.escalates(current, requested) and payload.granted_capabilities is None:
            raise ValidationError(
                "This version requests more than the current grant; re-consent required",
                added=caps.diff(current, requested),
            )
        existing.version_id = version.id
        existing.granted_capabilities = granting.to_dict()
        installation = existing

    # The record this table exists for: which human granted which capabilities
    # to which plugin version, in which workspace, and when.
    await audit.record(
        db,
        actor=current_user,
        action="plugin.installed" if existing is None else "plugin.upgraded",
        resource_type="plugin",
        resource_id=plugin.id,
        workspace_id=workspace_id,
        detail={
            "slug": plugin.slug,
            "semver": version.semver,
            "artifact_digest": version.artifact_digest,
            "granted": granting.to_dict(),
        },
    )
    await db.flush()
    await db.commit()
    return InstallationRead.model_validate(installation)


@router.get(
    "/workspaces/{workspace_id}/installations/{plugin_id}/preview/{version_id}",
    response_model=UpgradePreview,
)
async def preview_upgrade(
    workspace_id: uuid.UUID,
    plugin_id: uuid.UUID,
    version_id: uuid.UUID,
    _member: WorkspaceMember = Depends(require_workspace_role(WorkspaceRole.MEMBER)),
    db: AsyncSession = Depends(get_db),
) -> UpgradePreview:
    """What upgrading would newly require — the consent prompt's contents.

    Reports the *delta*, not the whole manifest: the change is the part a user
    must not miss, and restating everything buries it.
    """
    installation = (
        await db.execute(
            select(PluginInstallation).where(
                PluginInstallation.workspace_id == workspace_id,
                PluginInstallation.plugin_id == plugin_id,
            )
        )
    ).scalar_one_or_none()
    if installation is None:
        raise NotFoundError("Installation not found", plugin_id=str(plugin_id))

    version = await db.get(PluginVersion, version_id)
    if version is None or version.plugin_id != plugin_id:
        raise NotFoundError("Version not found", version_id=str(version_id))

    current = _parse_or_422(installation.granted_capabilities)
    requested = _parse_or_422(version.capability_manifest)

    return UpgradePreview(
        from_version_id=installation.version_id,
        to_version_id=version.id,
        escalates=caps.escalates(current, requested),
        added_capabilities=caps.diff(current, requested),
    )


@router.get("/workspaces/{workspace_id}/installations", response_model=list[InstallationRead])
async def list_installations(
    workspace_id: uuid.UUID,
    _member: WorkspaceMember = Depends(require_workspace_role(WorkspaceRole.MEMBER)),
    db: AsyncSession = Depends(get_db),
) -> list[InstallationRead]:
    rows = (
        (
            await db.execute(
                select(PluginInstallation).where(PluginInstallation.workspace_id == workspace_id)
            )
        )
        .scalars()
        .all()
    )
    return [InstallationRead.model_validate(row) for row in rows]


@router.delete("/workspaces/{workspace_id}/installations/{plugin_id}", response_model=Message)
async def uninstall_plugin(
    workspace_id: uuid.UUID,
    plugin_id: uuid.UUID,
    _member: WorkspaceMember = Depends(require_workspace_role(WorkspaceRole.ADMIN)),
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Message:
    """Remove an installation, dropping its capability grant with it."""
    installation = (
        await db.execute(
            select(PluginInstallation).where(
                PluginInstallation.workspace_id == workspace_id,
                PluginInstallation.plugin_id == plugin_id,
            )
        )
    ).scalar_one_or_none()
    if installation is None:
        raise NotFoundError("Installation not found", plugin_id=str(plugin_id))

    await audit.record(
        db,
        actor=current_user,
        action="plugin.uninstalled",
        resource_type="plugin",
        resource_id=plugin_id,
        workspace_id=workspace_id,
        detail={"revoked": installation.granted_capabilities},
    )
    await db.delete(installation)
    await db.commit()
    return Message(message="Plugin uninstalled")
