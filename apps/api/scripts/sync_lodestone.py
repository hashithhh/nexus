"""Copy every chunk vector from Postgres into Lodestone.

Postgres is the system of record (see app/rag/vector_backend.py); Lodestone
holds a derived copy. Run this:

* once when switching to VECTOR_BACKEND=lodestone, to load existing chunks;
* after scripts/reindex_embeddings.py, which rewrites vectors in Postgres only;
* after a crash or failed request that may have left a row without its vector.

It also fills in embeddings.vector_key for rows written before migration 0013.
Lodestone writes are upserts, so re-running is safe. It does not remove
vectors whose rows are gone: search already ignores those, and a full clean-up
is to start lodestone_server on an empty --dir and run this script.

Usage (from apps/api, with the venv active and lodestone_server running)::

    python scripts/sync_lodestone.py
"""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import dispose_engine, get_session_factory
from app.models.rag import Embedding
from app.rag.vector_backend import LodestoneClient, vector_key


async def main() -> None:
    parser = argparse.ArgumentParser(description="Copy chunk vectors into Lodestone.")
    parser.add_argument("--batch-size", type=int, default=256)
    parser.add_argument("--url", default=None, help="lodestone_server URL (default: LODESTONE_URL)")
    args = parser.parse_args()

    settings = get_settings()
    client = LodestoneClient(args.url or settings.lodestone_url)
    factory = get_session_factory()
    copied = keyed = 0
    try:
        async with factory() as db:
            offset = 0
            while True:
                rows = (
                    (
                        await db.execute(
                            select(Embedding)
                            .order_by(Embedding.id)
                            .offset(offset)
                            .limit(args.batch_size)
                        )
                    )
                    .scalars()
                    .all()
                )
                if not rows:
                    break
                for row in rows:
                    if row.vector_key is None:
                        row.vector_key = vector_key(row.chunk_id)
                        keyed += 1
                    await client.upsert(row.vector_key, list(row.embedding))
                    copied += 1
                await db.commit()
                offset += len(rows)
                print(f"copied {copied}")
    finally:
        await client.aclose()
        await dispose_engine()
    print(f"done. {copied} vectors in Lodestone, {keyed} keys filled in.")


if __name__ == "__main__":
    asyncio.run(main())
