"""Learned retrieval ranking state (Phase 6, Capability 2).

Static similarity is a prior, not evidence. These tables hold what the system
has actually *measured*: which retrieval features predicted a chunk causally
contributing to an answer, and which documents have historically proven useful.

Both are written only by the off-request-path learner
(:mod:`app.attribution.recalibration`) and read by the ranker. Weight sets are
versioned and one row is ``active`` at a time, so a bad training round can be
rolled back by flipping the flag rather than retraining.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.db.types import GUID


class RetrievalWeightSet(Base, TimestampMixin):
    """One trained set of retrieval feature weights.

    The weights parameterize a logistic model over a candidate's retrieval
    features; ``bias`` is the intercept. Defaults reproduce a neutral model, so
    an untrained deployment ranks exactly as it did before Phase 6.
    """

    __tablename__ = "retrieval_weight_sets"

    version: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    w_vector: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    w_keyword: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    w_hybrid: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    w_rank: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    w_prior: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    bias: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    trained_on_samples: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    positive_samples: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    log_loss: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    trained_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RetrievalDocumentPrior(Base, TimestampMixin):
    """How useful a document has proven, measured across attributed turns.

    ``usefulness`` is the shrunk rate at which this document's chunks were
    measured to causally contribute — shrunk toward the global rate so a
    document seen twice cannot outrank one with a long track record.
    """

    __tablename__ = "retrieval_document_priors"

    document_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, unique=True, index=True)
    usefulness: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    contributed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
