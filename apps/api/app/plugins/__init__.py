"""Plugin ecosystem — Phase 8. INCOMPLETE.

What exists: capability manifests (:mod:`app.plugins.manifest`) and the
registry models (:mod:`app.models.plugin`).

What does not exist yet, and is required before any of this is functional:

* the Alembic migration creating the three tables (next revision after 0010);
* the runtime dispatch over wasm / remote / in-process (ADR-0005);
* the registry API — publish, review, install, upgrade, yank;
* enforcement of granted capabilities at invocation time;
* tests for all of the above.

Nothing here is wired into the application. Importing this package has no
effect on a running server, and no route reaches it.
"""
