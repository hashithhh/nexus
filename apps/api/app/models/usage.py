"""One usage row per admitted turn, keyed by its public message UUID."""

import uuid

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.db.types import GUID


class TurnUsage(Base, TimestampMixin):
    __tablename__ = "turn_usage"
    __table_args__ = (Index("ix_turn_owner_created", "owner_id", "created_at"),)
    owner_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id", ondelete="CASCADE"))
    state: Mapped[str] = mapped_column(String(16))
    calls: Mapped[int] = mapped_column(default=0)
    tokens: Mapped[int] = mapped_column(default=0)
    duration_ms: Mapped[int | None]
