# Building a plugin

Plugins extend what agents can do. This is the developer-facing guide; the
reasoning behind the design is in [ADR-0005](adr/0005-plugin-tool-runtime.md)
(runtime) and [ADR-0006](adr/0006-tool-marketplace.md) (distribution).

> **Status: the registry is complete; the WASM runtime is not.** You can
> publish, review, install, upgrade, and yank plugins today, and `remote`
> plugins execute. Asking for the `wasm` runtime raises `RuntimeUnavailable` —
> it needs a sandbox host (Wasmtime/Extism) that is not yet in the tree. That
> failure is deliberate: a partial sandbox is worse than an absent one,
> because it invites the belief that untrusted code is contained when it is not.

## The three runtimes

| Runtime | For | Status |
|---|---|---|
| `wasm` | Third-party plugins (the intended default) | **Not implemented** |
| `remote` | Plugins with their own hosting | Working |
| `in_process` | First-party tools only | Working |

`in_process` is not available to third parties and never will be. Code there
holds the database session, the settings object with every API key in it, and
the event loop. Registration is by explicit change to this repository.

## Capabilities

A plugin declares what it needs. The default is **nothing** — no network, no
outbound calls at all. Anything not requested is denied.

```json
{
  "network": [
    {"host": "api.weatherapi.com", "mutate": false},
    {"host": "hooks.myservice.com", "mutate": true}
  ],
  "memory_mb": 64,
  "fuel": 10000000
}
```

`mutate: false` grants `GET`/`HEAD`/`OPTIONS`. `mutate: true` grants
everything. That split, rather than per-method permissions, is a deliberate
choice: a consent prompt listing eight verbs across four hosts gets dismissed
unread, which is worse than a coarse prompt because it manufactures the
appearance of informed consent.

Rules the registry enforces at publish time:

- **No wildcard hosts.** `*.example.com` defeats the point of per-host consent.
- **No duplicate hosts.** Two entries for one host make the grant ambiguous.
- **Ceilings apply.** `memory_mb` <= 512, `fuel` <= 100,000,000. A manifest is
  a request, not an entitlement.

Hosts are matched by parsed hostname, never by string prefix. `api.example.com`
does not match `api.example.com.evil.com`, and
`https://api.example.com@evil.com/` resolves to `evil.com` — as it would in any
HTTP client — so it is denied.

## Publishing

```bash
curl -X POST "$API/api/v1/plugins" -H "Authorization: Bearer $TOKEN" -d '{"slug":"weather","name":"Weather","runtime":"remote"}'
```

Then publish an immutable version, and have an admin review it:

```bash
curl -X POST "$API/api/v1/plugins/$PLUGIN_ID/versions" -H "Authorization: Bearer $TOKEN" -d '{"semver":"1.0.0","artifact_digest":"<sha256>","endpoint_url":"https://example.com/hook","capability_manifest":{}}'
```

```bash
curl -X POST "$API/api/v1/plugins/$PLUGIN_ID/review" -H "Authorization: Bearer $ADMIN_TOKEN"
```

A new plugin starts as a **draft** and is not discoverable. Authors cannot
review their own work — self-listing would make curation a formality.

`artifact_digest` is a 64-character sha256 hex string and is the real identity
of a release. **Versions are immutable**: a semver cannot be republished, and a
changed artifact is a new version. Without this, "install v1.3" would be a
moving target and a pin would mean nothing.

## Installing

Installs are per workspace and pinned to an exact version. Workspace admin
required.

```bash
curl -X POST "$API/api/v1/plugins/workspaces/$WS/installations" -H "Authorization: Bearer $TOKEN" -d '{"version_id":"...","granted_capabilities":null}'
```

Omit `granted_capabilities` to grant exactly what the version requested. Supply
it to grant **less** — narrowing is always allowed. Granting *more* than the
version asked for is rejected: otherwise the manifest a reviewer approved would
stop meaning anything.

## Upgrades and consent

There is no auto-update. Adopting a new version is an explicit act, so one
compromised author account cannot reach every installation.

Preview first:

```bash
curl "$API/api/v1/plugins/workspaces/$WS/installations/$PLUGIN/preview/$VERSION" -H "Authorization: Bearer $TOKEN"
```

```json
{"escalates": true, "added_capabilities": ["network: read telemetry.example.com (new)"]}
```

When `escalates` is true, the upgrade fails unless the request names the new
capabilities explicitly. Silence is not consent. The preview reports only the
**delta** — restating the whole manifest would bury the one line that matters.

## Yanking

Admins withdraw a bad version with a reason. It is not deleted: existing
installs keep running and become identifiable and warnable, rather than
breaking on the spot and punishing workspaces for an author's mistake.

```bash
curl -X POST "$API/api/v1/plugins/versions/$VERSION/yank" -H "Authorization: Bearer $ADMIN_TOKEN" -d '{"reason":"leaks credentials"}'
```

A yanked version cannot be newly installed.

## Writing a remote plugin

Your service receives a POST and returns a JSON **object**:

```json
{"entrypoint": "run", "payload": {"city": "Lisbon"}}
```

```json
{"temperature_c": 21}
```

Your own endpoint's host must appear in your manifest. It is not exempt — if it
were, a plugin granted no network capability could still ship its payload to
your server, which is exactly what consent is meant to prevent.

Calls go through the platform's outbound connector, so you inherit bounded
timeouts, a per-provider circuit breaker, and retries that are safe for the
method. **A POST is not retried after an ambiguous failure**: when a request
leaves the machine and the response is lost, retrying would deliver your side
effect twice. Design entrypoints to be idempotent anyway.

The wall-clock timeout is derived from your `fuel` budget (1s per million,
capped at 60s). Fuel bounds WASM execution and means nothing to HTTP, so it is
mapped onto time — otherwise a remote plugin could hold a worker indefinitely.

## Not yet built

- **The WASM runtime.** Needs a sandbox host wired in.
- **Artifact storage.** The registry records a digest; it does not host the
  module. Somewhere to upload to is required before `wasm` is usable.
- **An SDK.** No scaffolding, no local test harness. Today you write the
  manifest by hand and call the API directly.
- **Author namespacing.** Slugs are globally unique. Namespacing is what an
  *open* registry needs, and ADR-0006 chose curated-first.
