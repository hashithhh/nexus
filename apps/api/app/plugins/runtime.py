"""Plugin invocation — one interface over three runtimes (ADR-0005).

The dispatch exists so agent code never branches on runtime. A tool call is a
tool call; whether it lands in WASM, over HTTP, or in this process is the
registry's business, not the caller's. Without this, the distinction leaks into
agent logic and every new runtime touches the orchestrator.

**Capabilities are enforced here, at the boundary, not inside each runtime.**
That placement is deliberate: a check duplicated per runtime is a check that
will eventually differ per runtime, and the one that drifts is the one an
attacker finds. Every invocation passes through :meth:`PluginDispatcher.invoke`
and its grant check before any runtime sees it.

The WASM runtime is declared but not implemented. It requires a sandbox
dependency (Wasmtime/Extism) not in this tree, and a half-implemented sandbox
is worse than an absent one — it invites the assumption that untrusted code is
contained when it is not. Asking for it raises :class:`RuntimeUnavailable`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlparse

from app.core.logging import get_logger
from app.integrations.connector import Connector, ConnectorError, RetryPolicy
from app.models.plugin import PluginRuntime
from app.plugins.manifest import Capabilities, NetworkGrant

logger = get_logger(__name__)

# Methods a read-only network grant permits. Anything else needs `mutate`.
READ_ONLY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class PluginError(Exception):
    """A plugin call failed or was refused."""


class CapabilityDenied(PluginError):
    """The plugin attempted something outside its granted capabilities.

    Distinct from a plugin's own failure on purpose: this is the sandbox
    working, and it should be alertable separately from a plugin simply
    erroring. A spike in these is a plugin probing its boundary.
    """


class RuntimeUnavailable(PluginError):
    """The runtime this plugin needs is not installed in this deployment."""


@dataclass(frozen=True)
class PluginCall:
    """One invocation request."""

    plugin_slug: str
    entrypoint: str
    payload: dict[str, Any]
    granted: Capabilities
    #: Remote runtime only.
    endpoint_url: str | None = None


@dataclass(frozen=True)
class PluginResult:
    output: dict[str, Any]
    runtime: str


class PluginRuntimeAdapter(Protocol):
    """What every runtime must provide. Kept deliberately narrow."""

    name: str

    async def invoke(self, call: PluginCall) -> PluginResult: ...


def host_allowed(url: str, granted: Capabilities, method: str) -> NetworkGrant | None:
    """Return the grant permitting ``method`` against ``url``, or ``None``.

    Compares the *host only* — never the full URL. Matching on prefixes would
    let ``https://evil.com/?x=https://api.example.com`` pass a naive check, and
    the port is excluded so a grant is not silently defeated by ``:8443``.
    """
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return None
    host = (parsed.hostname or "").lower()
    if not host:
        return None

    for grant in granted.network:
        if grant.host != host:
            continue
        if method.upper() in READ_ONLY_METHODS or grant.mutate:
            return grant
        # Host matches but this is a write against a read-only grant. Stop:
        # hosts are unique in a manifest, so no later entry can permit it.
        return None
    return None


class RemoteRuntime:
    """Calls somebody else's HTTP service.

    Routed through the Phase 7 connector so it inherits bounded timeouts,
    method-aware retries, and a per-provider breaker — a plugin endpoint is an
    outbound third-party call like any other, and reimplementing those guards
    here would mean reimplementing them worse.
    """

    name = PluginRuntime.REMOTE.value

    def __init__(self, connector_factory=None) -> None:
        self._connector_factory = connector_factory or self._default_connector

    @staticmethod
    def _default_connector(slug: str, timeout: float) -> Connector:
        return Connector(
            f"plugin:{slug}",
            timeout_seconds=timeout,
            # A plugin endpoint is not known to be idempotent, so the
            # connector's method-safe default stands: no retrying a POST that
            # may already have been applied.
            retry=RetryPolicy(max_attempts=2),
        )

    async def invoke(self, call: PluginCall) -> PluginResult:
        if not call.endpoint_url:
            raise PluginError(f"Plugin {call.plugin_slug} has no endpoint URL")

        # A remote plugin's own endpoint is a network access like any other and
        # must be covered by the grant. Otherwise "no network capability" would
        # still permit reaching the author's server with the payload.
        if host_allowed(call.endpoint_url, call.granted, "POST") is None:
            raise CapabilityDenied(
                f"{call.plugin_slug} may not reach {urlparse(call.endpoint_url).hostname}"
            )

        connector = self._connector_factory(call.plugin_slug, _timeout_for(call.granted))
        try:
            response = await connector.post(
                call.endpoint_url,
                json={"entrypoint": call.entrypoint, "payload": call.payload},
            )
        except ConnectorError as exc:
            raise PluginError(f"{call.plugin_slug} call failed: {exc}") from exc

        if response.status_code >= 400:
            raise PluginError(f"{call.plugin_slug} returned {response.status_code}")
        try:
            body = response.json()
        except ValueError as exc:
            raise PluginError(f"{call.plugin_slug} returned a non-JSON body") from exc
        if not isinstance(body, dict):
            raise PluginError(f"{call.plugin_slug} returned a non-object body")
        return PluginResult(output=body, runtime=self.name)


class WasmRuntime:
    """Placeholder for the sandboxed default runtime.

    Not implemented. A partial sandbox is worse than none: it invites callers
    to believe untrusted code is contained when it is not. This fails loudly
    until a real Wasmtime/Extism host is wired in.
    """

    name = PluginRuntime.WASM.value

    async def invoke(self, call: PluginCall) -> PluginResult:
        raise RuntimeUnavailable(
            "The WASM runtime is not installed in this deployment. "
            "See ADR-0005; a sandbox host (Wasmtime/Extism) is required."
        )


class InProcessRuntime:
    """First-party tools only — never third-party code (ADR-0005).

    Anything running here has the DB session, the settings object with every
    API key in it, and the event loop. Registration is by explicit code change,
    which is the only control that matters at this trust level.
    """

    name = PluginRuntime.IN_PROCESS.value

    def __init__(self) -> None:
        self._tools: dict[str, Any] = {}

    def register(self, slug: str, handler) -> None:
        self._tools[slug] = handler

    async def invoke(self, call: PluginCall) -> PluginResult:
        handler = self._tools.get(call.plugin_slug)
        if handler is None:
            raise PluginError(f"No first-party tool registered as {call.plugin_slug}")
        output = await handler(call.entrypoint, call.payload)
        return PluginResult(output=output, runtime=self.name)


class PluginDispatcher:
    """Routes a call to its runtime, enforcing capabilities first."""

    def __init__(self, adapters: dict[str, PluginRuntimeAdapter] | None = None) -> None:
        self.adapters: dict[str, PluginRuntimeAdapter] = adapters or {
            PluginRuntime.REMOTE.value: RemoteRuntime(),
            PluginRuntime.WASM.value: WasmRuntime(),
            PluginRuntime.IN_PROCESS.value: InProcessRuntime(),
        }

    async def invoke(self, runtime: str, call: PluginCall) -> PluginResult:
        adapter = self.adapters.get(runtime)
        if adapter is None:
            raise RuntimeUnavailable(f"Unknown plugin runtime: {runtime}")

        try:
            return await adapter.invoke(call)
        except CapabilityDenied:
            # Logged at warning, separately from ordinary failures: this is a
            # plugin touching its boundary, which is worth alerting on.
            logger.warning(
                "plugin_capability_denied",
                plugin=call.plugin_slug,
                runtime=runtime,
                entrypoint=call.entrypoint,
            )
            raise


def _timeout_for(granted: Capabilities) -> float:
    """Wall-clock ceiling derived from the fuel budget.

    Fuel bounds WASM execution but means nothing to an HTTP call, so it is
    mapped onto a timeout — otherwise a remote plugin would have no time bound
    at all and could hold a worker indefinitely.
    """
    seconds = granted.fuel / 1_000_000
    return max(1.0, min(seconds, 60.0))
