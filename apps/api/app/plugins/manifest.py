"""Capability manifests — what a plugin asks for, and what it was granted.

ADR-0006 fixed the granularity: **per-host, split by read versus write**. Not
"network access" (too coarse to mean anything to the person consenting) and not
per-method (a prompt listing eight verbs across four hosts gets dismissed
unread, which is worse than coarse — it manufactures the appearance of informed
consent).

Two operations carry the security weight here:

:func:`is_subset`
    A grant must never exceed the request, and a request must never exceed the
    grant at invocation time. Both directions are the same check.

:func:`escalates`
    Whether adopting a new version would require more than the workspace
    already granted. This is what turns a silent auto-update into a consent
    prompt, and it is the single control standing between "author's account is
    compromised" and "every installation is compromised".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Ceilings a workspace cannot grant past, whatever a plugin requests. A
# manifest is a request, not an entitlement.
MAX_MEMORY_MB = 512
MAX_FUEL = 100_000_000
DEFAULT_MEMORY_MB = 64
DEFAULT_FUEL = 10_000_000


class ManifestError(ValueError):
    """A manifest is malformed or asks for something not permitted."""


@dataclass(frozen=True)
class NetworkGrant:
    """Permission to reach one host."""

    host: str
    #: False grants read-only methods (GET/HEAD); True grants everything.
    mutate: bool = False

    def covers(self, other: NetworkGrant) -> bool:
        """True when this grant permits everything ``other`` permits."""
        if self.host != other.host:
            return False
        # A read-only grant cannot cover a mutating one; the reverse is fine.
        return self.mutate or not other.mutate


@dataclass(frozen=True)
class Capabilities:
    """A parsed manifest: the complete set of what may be done."""

    network: tuple[NetworkGrant, ...] = ()
    memory_mb: int = DEFAULT_MEMORY_MB
    fuel: int = DEFAULT_FUEL

    def to_dict(self) -> dict[str, Any]:
        return {
            "network": [{"host": g.host, "mutate": g.mutate} for g in self.network],
            "memory_mb": self.memory_mb,
            "fuel": self.fuel,
        }

    @property
    def is_empty(self) -> bool:
        """True when nothing beyond pure computation is permitted."""
        return not self.network


def parse(raw: dict[str, Any] | None) -> Capabilities:
    """Parse and validate a manifest. Raises :class:`ManifestError`.

    The default is *nothing*: an absent or empty manifest yields no network
    access at all. Capabilities are granted, never assumed (ADR-0005).
    """
    if not raw:
        return Capabilities()
    if not isinstance(raw, dict):
        raise ManifestError("Manifest must be an object")

    grants: list[NetworkGrant] = []
    entries = raw.get("network", [])
    if not isinstance(entries, list):
        raise ManifestError("`network` must be a list")

    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ManifestError("Each network entry must be an object")
        host = entry.get("host")
        if not isinstance(host, str) or not host.strip():
            raise ManifestError("Each network entry needs a non-empty `host`")
        host = host.strip().lower()
        # A wildcard host would defeat the point of per-host consent.
        if "*" in host:
            raise ManifestError("Wildcard hosts are not permitted")
        if host in seen:
            raise ManifestError(f"Duplicate host in manifest: {host}")
        seen.add(host)
        grants.append(NetworkGrant(host=host, mutate=bool(entry.get("mutate", False))))

    return Capabilities(
        network=tuple(sorted(grants, key=lambda g: g.host)),
        memory_mb=_bounded(raw.get("memory_mb"), DEFAULT_MEMORY_MB, MAX_MEMORY_MB, "memory_mb"),
        fuel=_bounded(raw.get("fuel"), DEFAULT_FUEL, MAX_FUEL, "fuel"),
    )


def is_subset(inner: Capabilities, outer: Capabilities) -> bool:
    """True when ``inner`` asks for nothing beyond what ``outer`` permits."""
    for grant in inner.network:
        if not any(allowed.covers(grant) for allowed in outer.network):
            return False
    return inner.memory_mb <= outer.memory_mb and inner.fuel <= outer.fuel


def escalates(granted: Capabilities, requested: Capabilities) -> bool:
    """True when ``requested`` needs more than ``granted`` already allows.

    The consent trigger. An upgrade that escalates must be re-approved by a
    human; one that does not can be adopted without a prompt.
    """
    return not is_subset(requested, granted)


def diff(granted: Capabilities, requested: Capabilities) -> list[str]:
    """Human-readable list of what a version wants beyond the current grant.

    Rendered in a consent prompt, so it says what *changed* rather than
    restating the whole manifest — the change is the part a user must not miss.
    """
    added: list[str] = []
    for grant in requested.network:
        match = next((g for g in granted.network if g.host == grant.host), None)
        if match is None:
            verb = "read and write" if grant.mutate else "read"
            added.append(f"network: {verb} {grant.host} (new)")
        elif grant.mutate and not match.mutate:
            added.append(f"network: write access to {grant.host} (was read-only)")
    if requested.memory_mb > granted.memory_mb:
        added.append(f"memory: {granted.memory_mb}MB -> {requested.memory_mb}MB")
    if requested.fuel > granted.fuel:
        added.append(f"fuel: {granted.fuel} -> {requested.fuel}")
    return added


def _bounded(value: Any, default: int, ceiling: int, field: str) -> int:
    if value is None:
        return default
    if not isinstance(value, int) or isinstance(value, bool):
        raise ManifestError(f"`{field}` must be an integer")
    if value <= 0:
        raise ManifestError(f"`{field}` must be positive")
    if value > ceiling:
        raise ManifestError(f"`{field}` exceeds the maximum of {ceiling}")
    return value
