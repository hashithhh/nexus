"""Phase 8 — plugin runtime dispatch and capability enforcement.

Enforcement lives at the dispatch boundary, so this is where a bypass would
show up. The tests are written as attempts to reach a host the grant does not
cover, because that is the attack: a plugin does not announce that it is
exceeding its permissions, it just makes the call.

The two that carry the most weight:

* `test_a_url_that_merely_mentions_a_granted_host_is_denied` — substring or
  prefix matching on URLs is the classic way this check gets defeated.
* `test_a_remote_plugin_cannot_call_its_own_endpoint_without_a_grant` — the
  endpoint is a network access like any other. Exempting it would mean "no
  network capability" still permits shipping the payload to the author.
"""

from __future__ import annotations

import httpx
import pytest

from app.plugins.manifest import Capabilities, NetworkGrant
from app.plugins.runtime import (
    CapabilityDenied,
    InProcessRuntime,
    PluginCall,
    PluginDispatcher,
    PluginError,
    RemoteRuntime,
    RuntimeUnavailable,
    WasmRuntime,
    host_allowed,
)


def granted(*hosts: tuple[str, bool], fuel: int = 10_000_000) -> Capabilities:
    return Capabilities(network=tuple(NetworkGrant(host=h, mutate=m) for h, m in hosts), fuel=fuel)


class StubConnector:
    """Stands in for the Phase 7 connector without touching the network."""

    def __init__(self, response: httpx.Response | Exception) -> None:
        self.response = response
        self.calls: list[str] = []

    async def post(self, url: str, **_kwargs) -> httpx.Response:
        self.calls.append(url)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def remote_with(response) -> tuple[RemoteRuntime, StubConnector]:
    stub = StubConnector(response)
    return RemoteRuntime(connector_factory=lambda _slug, _timeout: stub), stub


# --------------------------------------------------------- host matching


def test_a_granted_host_is_allowed() -> None:
    assert host_allowed("https://api.example.com/v1/x", granted(("api.example.com", False)), "GET")


def test_a_url_that_merely_mentions_a_granted_host_is_denied() -> None:
    """Substring matching is how this check classically gets defeated."""
    caps = granted(("api.example.com", True))

    assert host_allowed("https://evil.com/?x=https://api.example.com", caps, "GET") is None
    assert host_allowed("https://api.example.com.evil.com/x", caps, "GET") is None
    assert host_allowed("https://notapi.example.com/x", caps, "GET") is None


def test_userinfo_in_the_url_cannot_spoof_the_host() -> None:
    """`https://api.example.com@evil.com/` resolves to evil.com, not the
    granted host — parsing must agree with what the client will dial."""
    caps = granted(("api.example.com", True))

    assert host_allowed("https://api.example.com@evil.com/x", caps, "GET") is None


def test_a_port_does_not_defeat_a_grant() -> None:
    """The grant is per host; :8443 is the same server."""
    assert host_allowed(
        "https://api.example.com:8443/x", granted(("api.example.com", False)), "GET"
    )


def test_host_matching_is_case_insensitive() -> None:
    assert host_allowed("https://API.Example.COM/x", granted(("api.example.com", False)), "GET")


def test_a_write_against_a_read_only_grant_is_denied() -> None:
    caps = granted(("api.example.com", False))

    assert host_allowed("https://api.example.com/x", caps, "GET") is not None
    assert host_allowed("https://api.example.com/x", caps, "POST") is None
    assert host_allowed("https://api.example.com/x", caps, "DELETE") is None


def test_a_write_grant_permits_reads_too() -> None:
    caps = granted(("api.example.com", True))

    assert host_allowed("https://api.example.com/x", caps, "GET") is not None
    assert host_allowed("https://api.example.com/x", caps, "POST") is not None


@pytest.mark.parametrize(
    "url", ["file:///etc/passwd", "ftp://api.example.com/x", "javascript:alert(1)", "not-a-url"]
)
def test_non_http_schemes_are_denied(url: str) -> None:
    """A grant is about HTTP hosts; anything else is out of scope entirely."""
    assert host_allowed(url, granted(("api.example.com", True)), "GET") is None


def test_an_empty_grant_allows_nothing() -> None:
    assert host_allowed("https://api.example.com/x", Capabilities(), "GET") is None


# ------------------------------------------------------------ remote runtime


@pytest.mark.asyncio
async def test_a_remote_plugin_cannot_call_its_own_endpoint_without_a_grant() -> None:
    """The endpoint is not exempt from the manifest.

    If it were, a plugin granted no network capability could still ship its
    payload to the author's server — which is the whole thing consent is for.
    """
    runtime, stub = remote_with(httpx.Response(200, json={}))
    call = PluginCall(
        plugin_slug="weather",
        entrypoint="run",
        payload={},
        granted=Capabilities(),
        endpoint_url="https://plugins.example.com/weather",
    )

    with pytest.raises(CapabilityDenied):
        await runtime.invoke(call)

    assert stub.calls == [], "nothing may be sent before the check passes"


@pytest.mark.asyncio
async def test_a_granted_remote_plugin_is_invoked() -> None:
    runtime, stub = remote_with(httpx.Response(200, json={"temp": 21}))
    call = PluginCall(
        plugin_slug="weather",
        entrypoint="run",
        payload={"city": "Lisbon"},
        granted=granted(("plugins.example.com", True)),
        endpoint_url="https://plugins.example.com/weather",
    )

    result = await runtime.invoke(call)

    assert result.output == {"temp": 21}
    assert result.runtime == "remote"
    assert stub.calls == ["https://plugins.example.com/weather"]


@pytest.mark.asyncio
async def test_a_read_only_grant_does_not_permit_a_remote_call() -> None:
    """Invoking a plugin POSTs a payload, so read-only is not enough."""
    runtime, _ = remote_with(httpx.Response(200, json={}))
    call = PluginCall(
        plugin_slug="weather",
        entrypoint="run",
        payload={},
        granted=granted(("plugins.example.com", False)),
        endpoint_url="https://plugins.example.com/weather",
    )

    with pytest.raises(CapabilityDenied):
        await runtime.invoke(call)


@pytest.mark.asyncio
async def test_a_non_object_response_is_rejected() -> None:
    """A plugin returning a bare list or string must not become the output
    shape callers assume is a dict."""
    runtime, _ = remote_with(httpx.Response(200, json=["not", "an", "object"]))
    call = PluginCall(
        plugin_slug="weather",
        entrypoint="run",
        payload={},
        granted=granted(("plugins.example.com", True)),
        endpoint_url="https://plugins.example.com/weather",
    )

    with pytest.raises(PluginError, match="non-object"):
        await runtime.invoke(call)


@pytest.mark.asyncio
async def test_an_error_status_surfaces_as_a_plugin_error() -> None:
    runtime, _ = remote_with(httpx.Response(500))
    call = PluginCall(
        plugin_slug="weather",
        entrypoint="run",
        payload={},
        granted=granted(("plugins.example.com", True)),
        endpoint_url="https://plugins.example.com/weather",
    )

    with pytest.raises(PluginError, match="500"):
        await runtime.invoke(call)


# --------------------------------------------------------- other runtimes


@pytest.mark.asyncio
async def test_the_wasm_runtime_fails_loudly_rather_than_pretending() -> None:
    """A partial sandbox is worse than an absent one — it invites the belief
    that untrusted code is contained when it is not."""
    call = PluginCall("x", "run", {}, Capabilities())

    with pytest.raises(RuntimeUnavailable, match="not installed"):
        await WasmRuntime().invoke(call)


@pytest.mark.asyncio
async def test_in_process_tools_must_be_explicitly_registered() -> None:
    runtime = InProcessRuntime()
    call = PluginCall("unregistered", "run", {}, Capabilities())

    with pytest.raises(PluginError, match="No first-party tool"):
        await runtime.invoke(call)


@pytest.mark.asyncio
async def test_a_registered_in_process_tool_runs() -> None:
    runtime = InProcessRuntime()

    async def handler(entrypoint: str, payload: dict) -> dict:
        return {"echo": payload, "entrypoint": entrypoint}

    runtime.register("echo", handler)
    result = await runtime.invoke(PluginCall("echo", "run", {"a": 1}, Capabilities()))

    assert result.output == {"echo": {"a": 1}, "entrypoint": "run"}


# --------------------------------------------------------------- dispatch


@pytest.mark.asyncio
async def test_an_unknown_runtime_is_refused() -> None:
    with pytest.raises(RuntimeUnavailable, match="Unknown"):
        await PluginDispatcher().invoke("quantum", PluginCall("x", "run", {}, Capabilities()))


@pytest.mark.asyncio
async def test_dispatch_routes_to_the_named_runtime() -> None:
    runtime = InProcessRuntime()

    async def handler(_entrypoint: str, _payload: dict) -> dict:
        return {"ok": True}

    runtime.register("tool", handler)
    dispatcher = PluginDispatcher(adapters={"in_process": runtime})

    result = await dispatcher.invoke("in_process", PluginCall("tool", "run", {}, Capabilities()))

    assert result.output == {"ok": True}
