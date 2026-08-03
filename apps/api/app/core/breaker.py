"""A minimal circuit breaker for optional dependencies.

Both the rate limiter and the shared cache treat Redis as *optional*: if it is
unavailable they degrade rather than fail. But degrading gracefully is only
half the job. If every request still attempts the dead dependency, an outage in
something non-critical adds a connection timeout to every request in the app —
which is how a cache outage becomes a latency incident.

This breaker is the other half. After a failure the dependency is skipped
outright for a cooldown, so an outage costs one slow call per cooldown instead
of one per request.

Deliberately not a full three-state breaker: there is no half-open probe count
and no failure threshold. One failure opens it; the first call after the
cooldown is the probe. For a dependency we are already prepared to do without,
that is the whole useful behaviour, and the states we are not modelling would
only add ways to be wrong.
"""

from __future__ import annotations

import time


class CircuitBreaker:
    """Skips a failing dependency for ``cooldown_seconds`` after an error."""

    def __init__(self, name: str, cooldown_seconds: float = 30.0) -> None:
        self.name = name
        self.cooldown_seconds = cooldown_seconds
        self._open_until = 0.0

    @property
    def is_open(self) -> bool:
        """True while the dependency should be skipped entirely."""
        return time.monotonic() < self._open_until

    def record_failure(self) -> None:
        self._open_until = time.monotonic() + self.cooldown_seconds

    def reset(self) -> None:
        """Close the circuit immediately.

        Used by tests so one test exercising the failure path cannot silently
        disable the dependency for every test that follows within the cooldown,
        turning real assertions into false passes.
        """
        self._open_until = 0.0
