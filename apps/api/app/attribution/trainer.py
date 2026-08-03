"""Periodic recalibration training — the step that closes the Phase 6 loop.

Capture measures which chunks caused an answer; the learner turns those
measurements into ranking weights. Without something *running* the learner,
though, no weight set is ever written, `load_active_weights` keeps returning
``None``, and the recalibrating ranker stays a permanent no-op. This module is
that something.

It reuses the same primitive as the capture scheduler — an ``asyncio`` task on
its own DB session — rather than introducing a scheduler dependency. Two
properties matter:

* the loop never raises into the app: a failed round is logged and the next
  one is attempted on schedule;
* training only ever *writes* weight sets. Whether they reach live ranking is
  the separate ``recalibration_enabled`` switch, so running the trainer on a
  deployment that has not opted in changes no user-visible behaviour.

Known limitation: the loop is per-process, so running the API with
``API_WORKERS > 1`` trains once per worker. Rounds are independent and the
newest version wins, so the result stays correct, but the work is duplicated —
set ``RECALIBRATION_TRAINING_ENABLED=false`` on all but one worker, or trigger
training through the admin endpoint instead.
"""

from __future__ import annotations

import asyncio
import contextlib

from app.attribution.recalibration import RecalibrationLearner, TrainingResult
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.session import get_session_factory

logger = get_logger(__name__)

# Floor on the configured interval. A misconfigured zero would otherwise spin
# the loop continuously and retrain against unchanged data.
_MIN_INTERVAL_SECONDS = 60.0


async def train_once() -> TrainingResult:
    """Run one training round on a dedicated session and commit it.

    Raises whatever the learner raises — callers decide how to react. The
    background loop swallows; the admin endpoint surfaces.
    """
    factory = get_session_factory()
    async with factory() as session:
        result = await RecalibrationLearner(session).train()
        await session.commit()
        return result


class RecalibrationTrainer:
    """Owns the background training loop for the application's lifetime."""

    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> bool:
        """Start the loop. Returns False when disabled or already running."""
        settings = get_settings()
        if not settings.recalibration_training_enabled:
            logger.info("recalibration_trainer_disabled")
            return False
        if self.running:
            return False
        self._task = asyncio.create_task(self._loop())
        logger.info(
            "recalibration_trainer_started",
            interval_minutes=settings.recalibration_train_interval_minutes,
        )
        return True

    async def stop(self) -> None:
        """Cancel the loop and wait for it to unwind."""
        task, self._task = self._task, None
        if task is None or task.done():
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        logger.info("recalibration_trainer_stopped")

    async def _loop(self) -> None:
        """Sleep, train, repeat — until cancelled.

        Sleeps *first* so startup pays nothing and a crash-looping process
        cannot hammer training on every restart.
        """
        while True:
            await asyncio.sleep(self._interval_seconds())
            try:
                await train_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # A failed round must not kill the loop; the next one retries.
                logger.warning("recalibration_training_failed", error=str(exc))

    @staticmethod
    def _interval_seconds() -> float:
        minutes = get_settings().recalibration_train_interval_minutes
        return max(minutes * 60.0, _MIN_INTERVAL_SECONDS)


# One trainer per process, started and stopped by the application lifespan.
trainer = RecalibrationTrainer()
