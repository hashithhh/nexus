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

Every replica runs the loop, but only one trains per tick: the round is taken
under a cluster-wide leader lock (:mod:`app.core.leader`). Phase 6 shipped this
as a runbook step — "disable training on all but one worker" — which does not
survive autoscaling. Now ``API_WORKERS > 1`` and multiple replicas are both
safe with no per-instance configuration.

If Redis is unreachable the lock fails *closed* and no replica trains. That is
the deliberate direction: a delayed training round costs nothing, while every
replica assuming leadership is the stampede the lock exists to prevent.
"""

from __future__ import annotations

import asyncio
import contextlib

from app.attribution.recalibration import RecalibrationLearner, TrainingResult
from app.core.config import get_settings
from app.core.leader import elected
from app.core.logging import get_logger
from app.db.session import get_session_factory

logger = get_logger(__name__)

# Floor on the configured interval. A misconfigured zero would otherwise spin
# the loop continuously and retrain against unchanged data.
_MIN_INTERVAL_SECONDS = 60.0

# Cluster-wide lock so replicas do not all train the same data.
_TRAINING_LOCK = "recalibration-training"
# Held past the tick interval: a round that outruns its lease would let a
# second replica start training while the first is still going.
_LOCK_GRACE_SECONDS = 300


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
            interval = self._interval_seconds()
            await asyncio.sleep(interval)
            try:
                # Cluster-wide, not per-process: every replica ticks, exactly
                # one trains. The lease outlives the round so a slow trainer
                # does not hand leadership to a second replica mid-run.
                async with elected(
                    _TRAINING_LOCK, ttl_seconds=int(interval) + _LOCK_GRACE_SECONDS
                ) as is_leader:
                    if not is_leader:
                        continue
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
