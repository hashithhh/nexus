# ADR-0005: Plugin and tool runtime

Date: 2026-08-03
Status: **Withdrawn** (2026-08-04) — the plugin ecosystem was removed before
reaching `main`. The runtime decision below was never implemented: the WASM
host it depends on needs a dependency not in this tree and artifact storage
that does not exist, so what shipped was a registry for plugins that could not
run. Kept as a record, not as a description of the system.

The reasoning is still believed correct and should be the starting point if
plugins are revisited — particularly the conclusion that in-process Python is
not an option for untrusted code at any level of care. Implementation is
recoverable from git history at `da5c331`.

## Context

Phase 8 is a plugin ecosystem: third parties contribute tools that agents can
call. Before any of that is built, one question has to be answered, because
everything else follows from it — **where does third-party code execute?**

Getting this wrong is expensive in a specific way. Every plugin written against
the first runtime has to be rewritten if the runtime changes, so the decision
is effectively load-bearing from the first published plugin onward. It is
cheaper to decide it now, with nothing shipped, than after there is an
ecosystem to migrate.

The constraint that dominates: **plugin code is untrusted**. Not "written by
someone careless" — untrusted. A plugin author can read every environment
variable, open a socket, or spend the whole request budget, unless the runtime
makes those impossible rather than merely discouraged.

## Options considered

**In-process Python.** Import the plugin, call it. Trivially fast, trivially
integrated — and it hands untrusted code the database session, the settings
object with every API key in it, and the event loop. No sandbox worth the name
can be retrofitted onto this; Python has no supported way to sandbox untrusted
code in-process, and the historical attempts (`rexec`, `pysandbox`) were all
withdrawn as unfixable. Rejected on security.

**Subprocess with OS isolation.** Fork per call, drop privileges, apply seccomp
and rlimits. Genuinely isolates, but the isolation quality is entirely
OS-specific — the seccomp path is Linux-only, so local development on macOS and
Windows would run with materially weaker isolation than production. A security
boundary that only exists on one platform is one developers will unknowingly
test against. Also ~10-50ms of process startup per call.

**WASM (Wasmtime/Extism).** Deny-by-default by construction: no syscalls, no
filesystem, no network unless explicitly granted, with memory and fuel limits
in the runtime itself. Sub-millisecond instantiation. Identical behaviour on
every OS, so the boundary a developer tests locally is the one in production.
Cost: plugins compile to WASM rather than being plain Python, and the host
interface must be explicit.

**Remote HTTP.** The plugin is somebody else's service; we call it. Perfect
isolation, arbitrary languages, no sandbox to maintain. Costs a network round
trip per call, and moves the burden of hosting and uptime onto plugin authors —
which suppresses exactly the long tail of small plugins an ecosystem needs.

## Decision

**WASM as the default plugin runtime, with remote HTTP as a first-class second
option, and in-process reserved for first-party tools only.**

| Runtime | Used for | Trust |
|---|---|---|
| In-process | First-party tools shipped in this repo | Trusted |
| WASM | Third-party plugins | Untrusted, sandboxed |
| Remote HTTP | Plugins needing their own infrastructure or scale | Untrusted, network-isolated |

Concretely:

- Capabilities are **granted, never assumed**. A plugin declares what it needs
  (network hosts, HTTP methods, memory ceiling, fuel budget); the host grants a
  subset. The default grant is nothing.
- All host calls go through an explicit ABI. A plugin never receives a DB
  session, a settings object, or a raw socket — the categories of access that
  make in-process untenable.
- Every invocation is bounded by fuel and wall clock. A plugin cannot hang a
  worker, which is the failure mode most likely to occur by accident rather
  than malice.
- Remote plugins go through `app.integrations.connector` (Phase 7), so they
  inherit its timeouts, method-aware retries, and per-provider breaker rather
  than reimplementing them badly.

## Consequences

- Plugin authors compile to WASM instead of writing plain Python. This is the
  real cost of the decision and it will reduce the number of casual plugins.
  Accepted, because the alternative is a runtime where one bad plugin
  exfiltrates every API key in the process.
- Adds a runtime dependency (Wasmtime or Extism) not currently in the tree.
- The capability manifest is a public contract from the first published plugin.
  It needs to be versioned from day one, and it needs to be right — this is the
  part of Phase 8 most worth over-thinking.
- The three runtimes need one dispatch interface, or the tool-calling code will
  grow a branch per runtime and the distinction will leak into agent logic.
- Local development is unaffected in behaviour: WASM sandboxing is identical
  across operating systems, which was the deciding advantage over subprocess
  isolation.

## What is deliberately not decided here

Distribution and discovery — the registry, versioning, and review model — are
in [ADR-0006](0006-tool-marketplace.md). Keeping them separate matters: the
execution boundary is a security decision with one defensible answer, while
distribution is a product decision with several — and its answers were chosen
for reversibility rather than certainty.
