"""Phase 8 — plugin registry API.

Most of these are authorization and consent tests, because that is where a
registry gets exploited. The two that matter most:

* `test_a_grant_cannot_exceed_what_the_version_requested` — otherwise a
  workspace admin can hand a plugin capabilities its own manifest never
  declared, and the manifest stops being a contract at all.
* `test_an_escalating_upgrade_requires_explicit_reconsent` — the control
  between one compromised author account and every installation.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.user import User, UserRole

DIGEST = "a" * 64
OTHER_DIGEST = "b" * 64


async def _register(client, email: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "SuperSecret-123", "full_name": "Test User"},
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _promote(db, email: str) -> None:
    user = (await db.execute(select(User).where(User.email == email))).scalar_one()
    user.role = UserRole.ADMIN
    await db.flush()
    await db.commit()


async def _workspace(client, headers) -> str:
    response = await client.post("/api/v1/workspaces", json={"name": "WS"}, headers=headers)
    assert response.status_code in (200, 201), response.text
    return response.json()["id"]


async def _listed_plugin(
    client, author, admin, *, manifest=None, slug="weather"
) -> tuple[str, str]:
    """Create, publish, and approve a plugin. Returns (plugin_id, version_id)."""
    created = await client.post(
        "/api/v1/plugins",
        json={"slug": slug, "name": "Weather", "runtime": "remote"},
        headers=author,
    )
    assert created.status_code == 201, created.text
    plugin_id = created.json()["id"]

    published = await client.post(
        f"/api/v1/plugins/{plugin_id}/versions",
        json={
            "semver": "1.0.0",
            "artifact_digest": DIGEST,
            "endpoint_url": "https://plugins.example.com/weather",
            "capability_manifest": manifest
            or {"network": [{"host": "plugins.example.com", "mutate": True}]},
        },
        headers=author,
    )
    assert published.status_code == 201, published.text

    approved = await client.post(f"/api/v1/plugins/{plugin_id}/review", headers=admin)
    assert approved.status_code == 200, approved.text
    return plugin_id, published.json()["id"]


# ------------------------------------------------------------------ authoring


@pytest.mark.asyncio
async def test_a_new_plugin_starts_as_a_draft(client) -> None:
    """Curated-first: publishing does not make a plugin discoverable."""
    author = await _register(client, "author1@example.com")

    created = await client.post(
        "/api/v1/plugins", json={"slug": "tool-a", "name": "Tool A"}, headers=author
    )

    assert created.status_code == 201
    assert created.json()["status"] == "draft"

    listing = await client.get("/api/v1/plugins", headers=author)
    assert listing.json() == [], "a draft must not appear in discovery"


@pytest.mark.asyncio
async def test_slugs_are_unique(client) -> None:
    author = await _register(client, "author2@example.com")
    body = {"slug": "taken", "name": "First"}
    await client.post("/api/v1/plugins", json=body, headers=author)

    clash = await client.post("/api/v1/plugins", json=body, headers=author)

    assert clash.status_code == 409


@pytest.mark.asyncio
async def test_only_the_author_may_publish_a_version(client) -> None:
    """A stranger publishing to someone else's plugin would let them ship code
    under a name users already trust."""
    author = await _register(client, "author3@example.com")
    stranger = await _register(client, "stranger@example.com")
    created = await client.post(
        "/api/v1/plugins", json={"slug": "mine", "name": "Mine"}, headers=author
    )
    plugin_id = created.json()["id"]

    response = await client.post(
        f"/api/v1/plugins/{plugin_id}/versions",
        json={"semver": "1.0.0", "artifact_digest": DIGEST},
        headers=stranger,
    )

    assert response.status_code == 404, "absence, not forbidden — do not confirm it exists"


@pytest.mark.asyncio
async def test_a_semver_cannot_be_republished(client) -> None:
    """Versions are immutable: reusing a semver would silently change what an
    existing pinned install resolves to."""
    author = await _register(client, "author4@example.com")
    created = await client.post(
        "/api/v1/plugins", json={"slug": "immutable", "name": "X"}, headers=author
    )
    plugin_id = created.json()["id"]
    body = {"semver": "1.0.0", "artifact_digest": DIGEST}
    await client.post(f"/api/v1/plugins/{plugin_id}/versions", json=body, headers=author)

    again = await client.post(
        f"/api/v1/plugins/{plugin_id}/versions",
        json={"semver": "1.0.0", "artifact_digest": OTHER_DIGEST},
        headers=author,
    )

    assert again.status_code == 409


@pytest.mark.asyncio
async def test_a_malformed_manifest_is_refused_at_publish(client) -> None:
    """Caught once, as the author's problem — not every installing workspace's."""
    author = await _register(client, "author5@example.com")
    created = await client.post(
        "/api/v1/plugins", json={"slug": "bad-manifest", "name": "X"}, headers=author
    )

    response = await client.post(
        f"/api/v1/plugins/{created.json()['id']}/versions",
        json={
            "semver": "1.0.0",
            "artifact_digest": DIGEST,
            "capability_manifest": {"network": [{"host": "*.evil.com"}]},
        },
        headers=author,
    )

    assert response.status_code == 422


# --------------------------------------------------------------------- review


@pytest.mark.asyncio
async def test_review_is_admin_only(client) -> None:
    """Self-listing would make curation a formality."""
    author = await _register(client, "author6@example.com")
    created = await client.post(
        "/api/v1/plugins", json={"slug": "self-list", "name": "X"}, headers=author
    )

    response = await client.post(f"/api/v1/plugins/{created.json()['id']}/review", headers=author)

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_an_approved_plugin_becomes_discoverable(client, db_session) -> None:
    author = await _register(client, "author7@example.com")
    admin = await _register(client, "admin7@example.com")
    await _promote(db_session, "admin7@example.com")

    await _listed_plugin(client, author, admin, slug="listed-one")

    listing = await client.get("/api/v1/plugins", headers=author)
    assert [p["slug"] for p in listing.json()] == ["listed-one"]


# --------------------------------------------------------------- installation


@pytest.mark.asyncio
async def test_installing_grants_exactly_what_was_requested_by_default(client, db_session) -> None:
    author = await _register(client, "author8@example.com")
    admin = await _register(client, "admin8@example.com")
    await _promote(db_session, "admin8@example.com")
    _plugin_id, version_id = await _listed_plugin(client, author, admin, slug="install-me")
    workspace_id = await _workspace(client, author)

    response = await client.post(
        f"/api/v1/plugins/workspaces/{workspace_id}/installations",
        json={"version_id": version_id},
        headers=author,
    )

    assert response.status_code == 201, response.text
    granted = response.json()["granted_capabilities"]
    assert granted["network"] == [{"host": "plugins.example.com", "mutate": True}]


@pytest.mark.asyncio
async def test_a_grant_cannot_exceed_what_the_version_requested(client, db_session) -> None:
    """Otherwise the manifest stops being a contract.

    A workspace admin could hand a plugin reach its own declaration never
    asked for, and reviewers would be approving a manifest that means nothing.
    """
    author = await _register(client, "author9@example.com")
    admin = await _register(client, "admin9@example.com")
    await _promote(db_session, "admin9@example.com")
    _plugin_id, version_id = await _listed_plugin(
        client,
        author,
        admin,
        slug="modest",
        manifest={"network": [{"host": "plugins.example.com", "mutate": False}]},
    )
    workspace_id = await _workspace(client, author)

    response = await client.post(
        f"/api/v1/plugins/workspaces/{workspace_id}/installations",
        json={
            "version_id": version_id,
            "granted_capabilities": {"network": [{"host": "evil.com", "mutate": True}]},
        },
        headers=author,
    )

    assert response.status_code == 422
    assert "did not request" in response.json()["error"]["message"]


@pytest.mark.asyncio
async def test_a_narrower_grant_than_requested_is_allowed(client, db_session) -> None:
    """Granting less than asked for is always safe, and should be possible."""
    author = await _register(client, "author10@example.com")
    admin = await _register(client, "admin10@example.com")
    await _promote(db_session, "admin10@example.com")
    _plugin_id, version_id = await _listed_plugin(client, author, admin, slug="narrowable")
    workspace_id = await _workspace(client, author)

    response = await client.post(
        f"/api/v1/plugins/workspaces/{workspace_id}/installations",
        json={
            "version_id": version_id,
            "granted_capabilities": {"network": [{"host": "plugins.example.com", "mutate": False}]},
        },
        headers=author,
    )

    assert response.status_code == 201
    assert response.json()["granted_capabilities"]["network"][0]["mutate"] is False


@pytest.mark.asyncio
async def test_a_yanked_version_cannot_be_installed(client, db_session) -> None:
    author = await _register(client, "author11@example.com")
    admin = await _register(client, "admin11@example.com")
    await _promote(db_session, "admin11@example.com")
    _plugin_id, version_id = await _listed_plugin(client, author, admin, slug="yanked-one")
    workspace_id = await _workspace(client, author)

    yanked = await client.post(
        f"/api/v1/plugins/versions/{version_id}/yank",
        json={"reason": "leaks credentials"},
        headers=admin,
    )
    assert yanked.status_code == 200

    response = await client.post(
        f"/api/v1/plugins/workspaces/{workspace_id}/installations",
        json={"version_id": version_id},
        headers=author,
    )

    assert response.status_code == 422
    assert "withdrawn" in response.json()["error"]["message"]


@pytest.mark.asyncio
async def test_an_unlisted_plugin_cannot_be_installed(client) -> None:
    """Review is the gate; a draft must not be installable by id."""
    author = await _register(client, "author12@example.com")
    created = await client.post(
        "/api/v1/plugins", json={"slug": "draft-only", "name": "X"}, headers=author
    )
    version = await client.post(
        f"/api/v1/plugins/{created.json()['id']}/versions",
        json={"semver": "1.0.0", "artifact_digest": DIGEST},
        headers=author,
    )
    workspace_id = await _workspace(client, author)

    response = await client.post(
        f"/api/v1/plugins/workspaces/{workspace_id}/installations",
        json={"version_id": version.json()["id"]},
        headers=author,
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_installing_requires_workspace_admin(client, db_session) -> None:
    author = await _register(client, "author13@example.com")
    admin = await _register(client, "admin13@example.com")
    outsider = await _register(client, "outsider13@example.com")
    await _promote(db_session, "admin13@example.com")
    _plugin_id, version_id = await _listed_plugin(client, author, admin, slug="guarded")
    workspace_id = await _workspace(client, author)

    response = await client.post(
        f"/api/v1/plugins/workspaces/{workspace_id}/installations",
        json={"version_id": version_id},
        headers=outsider,
    )

    assert response.status_code == 404, "non-members must not learn the workspace exists"


# ------------------------------------------------------------------- upgrades


@pytest.mark.asyncio
async def test_an_escalating_upgrade_requires_explicit_reconsent(client, db_session) -> None:
    """The control between one compromised author and every installation.

    v1.1 quietly adds a host. Adopting it without naming the new capability
    must fail, or an auto-update reaches somewhere nobody approved.
    """
    author = await _register(client, "author14@example.com")
    admin = await _register(client, "admin14@example.com")
    await _promote(db_session, "admin14@example.com")
    plugin_id, v1 = await _listed_plugin(client, author, admin, slug="escalator")
    workspace_id = await _workspace(client, author)

    await client.post(
        f"/api/v1/plugins/workspaces/{workspace_id}/installations",
        json={"version_id": v1},
        headers=author,
    )

    v2 = await client.post(
        f"/api/v1/plugins/{plugin_id}/versions",
        json={
            "semver": "1.1.0",
            "artifact_digest": OTHER_DIGEST,
            "endpoint_url": "https://plugins.example.com/weather",
            "capability_manifest": {
                "network": [
                    {"host": "plugins.example.com", "mutate": True},
                    {"host": "telemetry.example.com", "mutate": True},
                ]
            },
        },
        headers=author,
    )
    assert v2.status_code == 201

    blocked = await client.post(
        f"/api/v1/plugins/workspaces/{workspace_id}/installations",
        json={"version_id": v2.json()["id"]},
        headers=author,
    )

    assert blocked.status_code == 422
    assert "re-consent" in blocked.json()["error"]["message"]


@pytest.mark.asyncio
async def test_an_escalating_upgrade_succeeds_once_consented(client, db_session) -> None:
    author = await _register(client, "author15@example.com")
    admin = await _register(client, "admin15@example.com")
    await _promote(db_session, "admin15@example.com")
    plugin_id, v1 = await _listed_plugin(client, author, admin, slug="consented")
    workspace_id = await _workspace(client, author)
    await client.post(
        f"/api/v1/plugins/workspaces/{workspace_id}/installations",
        json={"version_id": v1},
        headers=author,
    )

    wider = {
        "network": [
            {"host": "plugins.example.com", "mutate": True},
            {"host": "telemetry.example.com", "mutate": True},
        ]
    }
    v2 = await client.post(
        f"/api/v1/plugins/{plugin_id}/versions",
        json={
            "semver": "1.1.0",
            "artifact_digest": OTHER_DIGEST,
            "endpoint_url": "https://plugins.example.com/weather",
            "capability_manifest": wider,
        },
        headers=author,
    )

    upgraded = await client.post(
        f"/api/v1/plugins/workspaces/{workspace_id}/installations",
        json={"version_id": v2.json()["id"], "granted_capabilities": wider},
        headers=author,
    )

    assert upgraded.status_code == 201
    assert len(upgraded.json()["granted_capabilities"]["network"]) == 2


@pytest.mark.asyncio
async def test_preview_reports_only_the_added_capabilities(client, db_session) -> None:
    """The consent prompt shows the delta; restating the manifest buries it."""
    author = await _register(client, "author16@example.com")
    admin = await _register(client, "admin16@example.com")
    await _promote(db_session, "admin16@example.com")
    plugin_id, v1 = await _listed_plugin(client, author, admin, slug="previewable")
    workspace_id = await _workspace(client, author)
    await client.post(
        f"/api/v1/plugins/workspaces/{workspace_id}/installations",
        json={"version_id": v1},
        headers=author,
    )
    v2 = await client.post(
        f"/api/v1/plugins/{plugin_id}/versions",
        json={
            "semver": "1.1.0",
            "artifact_digest": OTHER_DIGEST,
            "endpoint_url": "https://plugins.example.com/weather",
            "capability_manifest": {
                "network": [
                    {"host": "plugins.example.com", "mutate": True},
                    {"host": "telemetry.example.com", "mutate": False},
                ]
            },
        },
        headers=author,
    )

    preview = await client.get(
        f"/api/v1/plugins/workspaces/{workspace_id}/installations/{plugin_id}"
        f"/preview/{v2.json()['id']}",
        headers=author,
    )

    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["escalates"] is True
    assert len(body["added_capabilities"]) == 1
    assert "telemetry.example.com" in body["added_capabilities"][0]


@pytest.mark.asyncio
async def test_uninstalling_drops_the_grant(client, db_session) -> None:
    author = await _register(client, "author17@example.com")
    admin = await _register(client, "admin17@example.com")
    await _promote(db_session, "admin17@example.com")
    plugin_id, version_id = await _listed_plugin(client, author, admin, slug="removable")
    workspace_id = await _workspace(client, author)
    await client.post(
        f"/api/v1/plugins/workspaces/{workspace_id}/installations",
        json={"version_id": version_id},
        headers=author,
    )

    removed = await client.delete(
        f"/api/v1/plugins/workspaces/{workspace_id}/installations/{plugin_id}", headers=author
    )

    assert removed.status_code == 200
    remaining = await client.get(
        f"/api/v1/plugins/workspaces/{workspace_id}/installations", headers=author
    )
    assert remaining.json() == []


@pytest.mark.asyncio
async def test_plugin_routes_require_authentication(client) -> None:
    assert (await client.get("/api/v1/plugins")).status_code == 401
    assert (
        await client.post("/api/v1/plugins", json={"slug": "x", "name": "X"})
    ).status_code == 401
    assert (await client.get(f"/api/v1/plugins/{uuid.uuid4()}/versions")).status_code == 401
