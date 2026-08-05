# ADR-0006: External tool marketplace

Date: 2026-08-03
Status: **Withdrawn** (2026-08-04) — the plugin ecosystem was removed before
reaching `main`. See [ADR-0005](0005-plugin-tool-runtime.md). Kept as a record
of the distribution reasoning, which does not depend on the runtime and would
apply again unchanged.

[ADR-0005](0005-plugin-tool-runtime.md) settles how a plugin *executes*. This
one covers how it gets found, installed, and updated.

Unlike the runtime decision — a security question with one defensible answer —
distribution is a product question with several. The decisions below are
therefore chosen to be **reversible in the direction we are likely to want**:
curated can open up later, but an open registry cannot be quietly closed once
authors have published into it. Where a choice was close, the tie went to the
option that keeps the other one available.

## Context

A plugin ecosystem needs four things beyond a sandbox: somewhere to publish,
a way to discover, a way to install at a pinned version, and a way to ship
updates without breaking installs. Each has a cheap wrong answer.

The failure mode worth designing against is not a malicious plugin on day one —
the WASM sandbox handles that. It is **a plugin that was fine and stops being
fine**: an author's account is compromised, or v1.4 silently adds a network
capability v1.3 did not have. Anything that auto-updates turns one compromised
author into every installation.

## Proposal

**Registry.** Plugins are rows in Postgres, not files on disk, because
installation is per-workspace and must be revocable centrally.

```
plugins          id, slug (unique), name, description, author_id,
                 runtime ('wasm' | 'remote'), status, created_at
plugin_versions  id, plugin_id, semver, artifact_digest (sha256),
                 capability_manifest (jsonb), published_at, yanked_at
installations    id, workspace_id, plugin_id, version_id,
                 granted_capabilities (jsonb), installed_by, installed_at
```

Three properties this shape buys:

- `artifact_digest` is the identity of what actually runs. A version is
  immutable once published; a changed artifact is a new version, never an
  update in place.
- `granted_capabilities` is stored per *installation*, not per plugin. The
  registry records what a plugin asks for; the workspace records what it was
  given. A plugin that later requests more does not silently receive it.
- `yanked_at` withdraws a bad version without deleting it, so existing installs
  can be identified and warned rather than breaking on the spot.

**Versioning.** Semver, and installs pin an exact version. No auto-update —
adopting a new version is an explicit act by a workspace admin. A version whose
capability manifest is a superset of the installed one requires re-consent
before it can be adopted, because "this plugin now also wants network access"
is exactly the change a user must not miss.

**Discovery.** Search over name, description, and declared capabilities, with
the capability set shown *before* install rather than buried in a detail page.
The install prompt should read like a permission dialog, because that is what
it is.

**Review.** Start curated: first-party review before a plugin is listed. This
does not scale, and it is not meant to — it is the right posture while volume
is low and the review criteria are still being learned. Automated checks
(artifact scanning, manifest diffing between versions, capability
justification) come first; opening publication to anyone is a later decision
that should be taken deliberately, with the automation already in place.

## Consequences

- Pinned versions mean stale installs. That is the correct trade against silent
  compromise, but it needs an actively maintained "update available" surface or
  installs will rot in place unnoticed.
- Curated review is a human bottleneck and will be the limiting factor on
  ecosystem growth. Accepted for now; revisit when the queue, rather than the
  hypothesis, is the problem.
- Per-installation capability grants mean the same plugin can hold different
  permissions in different workspaces. Support and debugging must always read
  the installation, never the plugin, or they will draw conclusions from the
  wrong record.
- Remote-runtime plugins have availability the registry does not control. A
  listing needs to reflect health, or a dead remote plugin is indistinguishable
  from a broken platform.

## Decisions on the four contested points

**1. Curated, not open — for now.** Publication requires first-party review.

This is the asymmetry argument: a curated registry can be opened later by
relaxing a gate, but an open registry cannot be closed once authors have
published into it without breaking their work and their trust. Curated is the
reversible direction, so it wins while the review criteria are still being
learned from real submissions rather than imagined ones.

Schema consequence: `plugins.slug` is globally unique with no author namespace.
Namespacing (`@author/plugin`) is what an open registry needs, and adding it
later is a migration on a table that will be small for exactly as long as the
registry stays curated. Deliberately deferred rather than built speculatively.

**2. No paid plugins in Phase 8.** Free only.

Explicitly *not* adding speculative pricing columns: an unused nullable
`price` field is a liability that invites half-implemented billing. When
billing is added it touches three paths — registry (author payout identity),
installation (entitlement), and invocation (metering) — and that cost is
accepted as the price of not guessing now. One property above makes the
retrofit tractable: `plugin_versions` are immutable, so pricing can attach
per-version without rewriting history.

**3. Remote plugin authors pay for their own compute.** We do not proxy,
subsidise, or meter it.

This has a shaping effect worth naming rather than discovering: remote plugins
will skew toward authors with a business model behind them, because someone has
to pay the hosting bill. The long tail of small, free, hobbyist plugins will
live on the WASM runtime, where we bear the (near-zero) execution cost. That is
a second, independent reason WASM is the default rather than remote HTTP —
ADR-0005 chose it on security, and the economics point the same way.

**4. Capabilities are per-host, split by read versus write.** Not per-method.

"Network access" is too coarse to be a meaningful consent prompt — it tells a
user nothing. Per-host-per-method is too fine: a prompt listing eight verbs
across four hosts will be dismissed unread, which is worse than a coarse prompt
because it manufactures the appearance of informed consent.

The line lands at *what could this plugin do to my data on that host*:

```json
{"network": [{"host": "api.example.com", "mutate": false},
             {"host": "hooks.example.com", "mutate": true}]}
```

`mutate: false` grants GET and HEAD; `mutate: true` grants everything. That is
a distinction a user can actually reason about. If real plugins show this is
wrong, the manifest is versioned and can gain precision without breaking
existing grants — a narrower grant is always a subset of a broader one.

## Still genuinely unknown

Not decisions being dodged — things that need data we do not have:

- **Review throughput.** Curated review will bottleneck; at what submission
  rate it becomes the limiting factor is unknowable until there are
  submissions. Revisit when the queue, not the hypothesis, is the problem.
- **Whether `mutate` is the right axis.** Chosen on reasoning about consent
  prompts, not on observed plugin behaviour. First twenty real manifests will
  either confirm it or not.
