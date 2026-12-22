"""Request-local token accounting and per-turn usage rows. No prompts or answers."""

from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.observability import TOKEN_USAGE
from app.models.usage import TurnUsage


@dataclass
class Meter:
    calls: int = 0
    tokens: int = 0


meter: ContextVar[Meter | None] = ContextVar("turn_meter", default=None)


def account(
    provider: str, model: str, incoming: object, outgoing: object, total: int | None
) -> None:
    current = meter.get()
    if isinstance(incoming, int) and isinstance(outgoing, int) and min(incoming, outgoing) >= 0:
        TOKEN_USAGE.labels(provider, "input").inc(incoming)
        TOKEN_USAGE.labels(provider, "output").inc(outgoing)
        total = incoming + outgoing
    elif total and total > 0:
        TOKEN_USAGE.labels(provider, "unsplit").inc(total)
    if current:
        current.tokens += max(0, total or 0)


def midnight() -> datetime:
    return datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


async def record_start(db: AsyncSession, owner: UUID, message: UUID) -> None:
    db.add(TurnUsage(id=message, owner_id=owner, state="started"))
    await db.commit()
