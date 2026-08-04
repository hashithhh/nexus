"""Phase 8 — capability manifests.

This module is the control standing between "one plugin author's account is
compromised" and "every installation of that plugin is compromised". A bug in
`is_subset` or `escalates` does not raise, does not log, and does not fail a
request — it silently grants a plugin more than the workspace approved. So
these tests are written adversarially: most of them are attempts to sneak past
the check rather than demonstrations that it works.

The two that matter most:

* `test_a_read_grant_does_not_cover_a_write_request` — the read/write axis is
  the entire consent distinction ADR-0006 chose. If it leaks in that direction,
  the prompt a user approved meant nothing.
* `test_a_new_host_is_an_escalation` — the upgrade path. Adding a host must
  force re-consent, or an auto-adopted version can reach anywhere.
"""

from __future__ import annotations

import pytest

from app.plugins.manifest import (
    DEFAULT_FUEL,
    DEFAULT_MEMORY_MB,
    MAX_FUEL,
    MAX_MEMORY_MB,
    Capabilities,
    ManifestError,
    NetworkGrant,
    diff,
    escalates,
    is_subset,
    parse,
)


def caps(*hosts: tuple[str, bool], memory_mb: int | None = None, fuel: int | None = None):
    """Build capabilities from (host, mutate) pairs."""
    return Capabilities(
        network=tuple(NetworkGrant(host=h, mutate=m) for h, m in hosts),
        memory_mb=memory_mb or DEFAULT_MEMORY_MB,
        fuel=fuel or DEFAULT_FUEL,
    )


# ---------------------------------------------------------------- parsing


def test_an_absent_manifest_grants_nothing() -> None:
    """Capabilities are granted, never assumed (ADR-0005)."""
    assert parse(None).is_empty
    assert parse({}).is_empty
    assert parse({"network": []}).network == ()


def test_hosts_are_normalised_so_case_cannot_smuggle_a_duplicate() -> None:
    parsed = parse({"network": [{"host": "  API.Example.COM  ", "mutate": True}]})

    assert parsed.network[0].host == "api.example.com"


def test_a_wildcard_host_is_refused() -> None:
    """A wildcard would defeat the entire point of per-host consent."""
    with pytest.raises(ManifestError, match="Wildcard"):
        parse({"network": [{"host": "*.example.com"}]})


def test_duplicate_hosts_are_refused() -> None:
    """Two entries for one host make the effective grant ambiguous."""
    with pytest.raises(ManifestError, match="Duplicate"):
        parse(
            {
                "network": [
                    {"host": "api.example.com", "mutate": False},
                    {"host": "api.example.com", "mutate": True},
                ]
            }
        )


def test_mutate_defaults_to_false() -> None:
    """The safer reading wins when the author is silent."""
    assert parse({"network": [{"host": "a.com"}]}).network[0].mutate is False


@pytest.mark.parametrize(
    "raw",
    [
        {"network": "not-a-list"},
        {"network": ["not-an-object"]},
        {"network": [{"host": ""}]},
        {"network": [{"host": "   "}]},
        {"network": [{}]},
    ],
)
def test_malformed_manifests_are_refused(raw) -> None:
    with pytest.raises(ManifestError):
        parse(raw)


def test_limits_are_capped_at_the_ceiling() -> None:
    """A manifest is a request, not an entitlement."""
    with pytest.raises(ManifestError, match="maximum"):
        parse({"memory_mb": MAX_MEMORY_MB + 1})
    with pytest.raises(ManifestError, match="maximum"):
        parse({"fuel": MAX_FUEL + 1})


@pytest.mark.parametrize("value", [0, -1, "64", 1.5, True])
def test_non_positive_or_non_integer_limits_are_refused(value) -> None:
    """`True` is in this list on purpose: bool is an int subclass in Python,
    so a careless check would accept `memory_mb: true` as 1MB."""
    with pytest.raises(ManifestError):
        parse({"memory_mb": value})


# ----------------------------------------------------------- subset checks


def test_identical_capabilities_are_a_subset() -> None:
    assert is_subset(caps(("a.com", False)), caps(("a.com", False)))


def test_a_read_grant_does_not_cover_a_write_request() -> None:
    """The load-bearing direction.

    Read/write is the whole consent distinction. If a read-only grant
    satisfied a write request, every prompt a user approved meant less than
    it said.
    """
    granted = caps(("a.com", False))
    requested = caps(("a.com", True))

    assert is_subset(requested, granted) is False


def test_a_write_grant_covers_a_read_request() -> None:
    """The safe direction: more permission covers less."""
    assert is_subset(caps(("a.com", False)), caps(("a.com", True)))


def test_an_ungranted_host_is_never_covered() -> None:
    assert is_subset(caps(("evil.com", False)), caps(("a.com", True))) is False


def test_a_partially_granted_set_is_not_a_subset() -> None:
    """One unapproved host is enough to fail the whole check."""
    granted = caps(("a.com", True))
    requested = caps(("a.com", True), ("b.com", False))

    assert is_subset(requested, granted) is False


def test_exceeding_a_resource_ceiling_is_not_a_subset() -> None:
    granted = caps(memory_mb=64, fuel=1000)

    assert is_subset(caps(memory_mb=65, fuel=1000), granted) is False
    assert is_subset(caps(memory_mb=64, fuel=1001), granted) is False
    assert is_subset(caps(memory_mb=64, fuel=1000), granted) is True


def test_empty_capabilities_are_a_subset_of_anything() -> None:
    """A plugin that asks for nothing is always installable."""
    assert is_subset(Capabilities(), caps(("a.com", True)))


# -------------------------------------------------------------- escalation


def test_a_new_host_is_an_escalation() -> None:
    """The upgrade consent trigger.

    Without this, adopting v1.4 of a compromised plugin silently grants it
    reach it never had in v1.3.
    """
    assert escalates(caps(("a.com", True)), caps(("a.com", True), ("b.com", False)))


def test_widening_read_to_write_is_an_escalation() -> None:
    assert escalates(caps(("a.com", False)), caps(("a.com", True)))


def test_narrowing_is_not_an_escalation() -> None:
    """A version that asks for less can be adopted without re-consent."""
    assert escalates(caps(("a.com", True), ("b.com", True)), caps(("a.com", False))) is False


def test_an_unchanged_manifest_is_not_an_escalation() -> None:
    assert escalates(caps(("a.com", True)), caps(("a.com", True))) is False


def test_raising_a_resource_limit_is_an_escalation() -> None:
    """Fuel and memory are capabilities too — a version that wants ten times
    the CPU is a change worth surfacing."""
    assert escalates(caps(memory_mb=64), caps(memory_mb=128))


# ------------------------------------------------------------------- diff


def test_diff_names_only_what_changed() -> None:
    """The prompt must show the delta, not restate the whole manifest —
    the change is the part a user must not miss."""
    changes = diff(
        caps(("a.com", True), ("b.com", False)),
        caps(("a.com", True), ("b.com", True), ("c.com", False)),
    )

    assert any("c.com" in c and "new" in c for c in changes)
    assert any("b.com" in c and "write" in c for c in changes)
    assert not any("a.com" in c for c in changes), "unchanged grants are noise"


def test_diff_is_empty_when_nothing_escalates() -> None:
    assert diff(caps(("a.com", True)), caps(("a.com", False))) == []


def test_diff_reports_resource_increases() -> None:
    changes = diff(caps(memory_mb=64, fuel=1000), caps(memory_mb=128, fuel=2000))

    assert any("memory" in c for c in changes)
    assert any("fuel" in c for c in changes)


def test_round_trip_through_to_dict_preserves_meaning() -> None:
    """Manifests are stored as JSON, so a lossy serialisation would let a
    grant change meaning between write and read."""
    original = parse({"network": [{"host": "b.com", "mutate": True}, {"host": "a.com"}]})

    assert parse(original.to_dict()) == original
