"""Process-local provider isolation. Transitions never await on the event loop."""

import time
from dataclasses import dataclass


@dataclass
class Breaker:
    failures: int = 0
    until: float = 0
    probing: bool = False

    def enter(self) -> bool:
        if self.probing or time.monotonic() < self.until:
            return False
        if self.until:
            self.probing = True
        return True

    def failed(self) -> None:
        self.failures += 1
        if self.probing or self.failures >= 3:
            self.until = time.monotonic() + 30
        self.probing = False

    def passed(self) -> None:
        self.failures = 0
        self.probing = False
        self.until = 0


breakers: dict[str, Breaker] = {}
