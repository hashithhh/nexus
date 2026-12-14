"""Lodestone D6: the same document search through pgvector and through Lodestone.

What this measures, and what it may not be used for, is fixed by Lodestone's
ADR-021 (github.com/hashithhh/loadstone, docs/adr/021-d6-scope.md): D6 is an
integration result. It shows both backends serving Nexus's document search over
the same rows, and reports recall against an exact scan and latency for each.
It draws no conclusion about which backend is better: the corpus is small, so
both indexes are close to exact, and with the hash embedding provider the
vectors carry term overlap, not meaning.

Each query is embedded once, then run through RetrievalService's pgvector path
(``_search_postgres``: one SQL query with ``<=>`` over pgvector's HNSW index)
and its Lodestone path (``_search_lodestone``: an HTTP search, then one SQL
lookup of the hits). Latency is per call, in process, embedding excluded, so
both sides include one Postgres round trip and Lodestone's side also includes
HTTP + JSON. Ground truth is an exact cosine scan in Python over the same rows.

Usage (from apps/api; Postgres with pgvector migrated to head, and
``lodestone_server --dim 384 --metric ip`` on an empty --dir)::

    VECTOR_BACKEND=lodestone python scripts/d6_lodestone.py CORPUS_DIR [CORPUS_DIR ...]
"""

from __future__ import annotations

import argparse
import asyncio
import math
import platform
import re
import statistics
import time
import uuid
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import dispose_engine, get_session_factory
from app.models.rag import Chunk, Document, Embedding
from app.models.user import User
from app.rag.retrieval.service import RetrievalService
from app.rag.vector_backend import LodestoneClient


def _queries(files: list[Path], limit: int) -> list[str]:
    """Markdown headings make natural, corpus-grounded queries."""
    seen: list[str] = []
    for path in files:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.match(r"#{1,4}\s+(.{12,})", line)
            if match:
                text = re.sub(r"[`*_\[\]()]", "", match.group(1)).strip()
                if text not in seen:
                    seen.append(text)
    return seen[:limit]


def _cos(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return 0.0 if na == 0 or nb == 0 else dot / (na * nb)


def _recall(found: list[float], exact: list[float], k: int) -> float:
    """Tie-aware recall@k on scores: a hit counts if it scores at least the
    exact k-th score (hash vectors tie often, so ids alone would undercount)."""
    if not exact:
        return 1.0
    floor = exact[min(k, len(exact)) - 1] - 1e-6
    return min(sum(1 for s in found if s >= floor), len(exact[:k])) / len(exact[:k])


def _pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(p * (len(ordered) - 1)))]


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("corpus", nargs="+", type=Path, help="directories of .md files")
    parser.add_argument("--queries", type=int, default=60)
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()

    settings = get_settings()
    files = sorted(f for d in args.corpus for f in d.rglob("*.md"))
    client = LodestoneClient()
    factory = get_session_factory()
    try:
        async with factory() as db:
            user = User(email=f"d6-{uuid.uuid4().hex[:8]}@example.invalid", hashed_password="!")
            db.add(user)
            await db.flush()
            owner = user.id
            service = RetrievalService(db, lodestone=client)
            for path in files:
                await service.ingest_document(
                    filename=path.name,
                    content=path.read_bytes(),
                    content_type="text/markdown",
                    owner_id=owner,
                )
            await db.commit()

            rows = (
                await db.execute(
                    select(Embedding.embedding)
                    .join(Chunk, Chunk.id == Embedding.chunk_id)
                    .join(Document, Document.id == Chunk.document_id)
                    .where(Document.owner_id == owner)
                )
            ).all()
            corpus = [list(r[0]) for r in rows]
            queries = _queries(files, args.queries)

            lat = {"pgvector": [], "lodestone": []}
            rec = {"pgvector": [], "lodestone": []}
            for query in queries:
                qv = await service.embedding_service.embed_query(query)
                exact = sorted((_cos(qv, v) for v in corpus), reverse=True)
                for name in ("pgvector", "lodestone"):
                    for i in range(args.repeats + 1):
                        t0 = time.perf_counter()
                        if name == "pgvector":
                            got = await service._search_postgres(qv, args.k, None, owner_id=owner)
                        else:
                            got = await service._search_lodestone(qv, args.k, None, owner_id=owner)
                        dt = (time.perf_counter() - t0) * 1e3
                        if i > 0:  # first call per query is warm-up
                            lat[name].append(dt)
                    rec[name].append(_recall([r.score for r in got], exact, args.k))

            print("# D6 (integration only, ADR-021): no conclusion may be drawn")
            print(f"platform        : {platform.platform()} / Python {platform.python_version()}")
            print(f"embeddings      : {service.embedding_service.model}, {len(corpus[0])} dims")
            print(f"corpus          : {len(files)} markdown files, {len(corpus)} chunks")
            print(f"queries         : {len(queries)} (markdown headings), k={args.k}")
            print(f"repeats         : {args.repeats} timed + 1 warm-up per query and backend")
            print(
                f"lodestone ef    : {settings.lodestone_ef}, overfetch {settings.lodestone_overfetch}"
            )
            print("pgvector        : HNSW index from migration 0002, default ef_search")
            print("backend    recall@k  p50 ms  p95 ms  (per call, embedding excluded)")
            for name in ("pgvector", "lodestone"):
                print(
                    f"{name:<10} {statistics.mean(rec[name]):8.3f}  "
                    f"{_pct(lat[name], 0.50):6.2f}  {_pct(lat[name], 0.95):6.2f}"
                )

            for doc_id in (
                await db.execute(select(Document.id).where(Document.owner_id == owner))
            ).scalars():
                await service.delete_document(doc_id)
            await db.delete(user)
            await db.commit()
    finally:
        await client.aclose()
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
