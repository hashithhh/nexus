"""Persist the live turn snapshot off the request path.

Only direct callers without a snapshot reconstruct retrieval. Historical
reconstruction can differ when history or the underlying corpus changes.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.models.attribution import AttributionRetrieval, AttributionRun
from app.rag.retrieval.context import ContextRetriever, RetrievalResult

logger = get_logger(__name__)


class AttributionCaptureService:
    """Persists a pending :class:`AttributionRun` plus its retrieved-chunk snapshot."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def capture(
        self,
        *,
        message_id: uuid.UUID,
        query: str,
        answer: str,
        user_id: uuid.UUID | None,
        agent_name: str | None = None,
        model_used: str | None = None,
        chunk_top_k: int = 5,
        retrieval: RetrievalResult | None = None,
    ) -> AttributionRun:
        """Store the run + per-chunk feature snapshot.

        Flushes but does not commit — the caller owns the transaction (the
        background scheduler commits its own session; tests assert on the shared
        session directly).
        """
        reconstructed = retrieval is None
        if retrieval is None:
            retrieval = await ContextRetriever(self.db).retrieve(
                query=query,
                user_id=user_id,
                chunk_top_k=chunk_top_k,
            )

        run = AttributionRun(
            message_id=message_id,
            user_id=user_id,
            query=query,
            answer=answer,
            route=retrieval.route,
            status="pending",
            run_metadata={
                "agent_name": agent_name,
                "reconstructed": reconstructed,
                "model_used": model_used,
                "chunk_count": retrieval.chunk_count,
            },
        )
        self.db.add(run)
        await self.db.flush()

        for rank, chunk in enumerate(retrieval.chunks):
            metadata = chunk.metadata or {}
            self.db.add(
                AttributionRetrieval(
                    run_id=run.id,
                    chunk_id=chunk.source_id,
                    document_id=_as_uuid(metadata.get("document_id")),
                    source=chunk.source,
                    rank=rank,
                    vector_score=float(chunk.vector_score),
                    keyword_score=float(chunk.keyword_score),
                    hybrid_score=float(chunk.hybrid_score),
                    content=chunk.content,
                    document_title=chunk.document_title,
                    heading=metadata.get("heading"),
                    page_start=metadata.get("page_start"),
                    page_end=metadata.get("page_end"),
                )
            )
        await self.db.flush()

        logger.info(
            "attribution_capture_stored",
            message_id=str(message_id),
            run_id=str(run.id),
            route=retrieval.route,
            chunks=retrieval.chunk_count,
        )
        return run


def _as_uuid(value: object) -> uuid.UUID | None:
    """Coerce a metadata value (often a stringified UUID) to a UUID or None."""
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None
