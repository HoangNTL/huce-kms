"""One-shot backfill script to synchronize governance metadata (is_deprecated, doc_number, issued_date)
from PostgreSQL `documents` to both `document_chunks.metadata` and Qdrant nested `metadata.*` + top-level `is_deprecated`.

Usage (run manually from apps/backend):
    uv run python scripts/backfill_qdrant_metadata.py [--dry-run]
"""

import asyncio
import logging
import re
import sys
from sqlalchemy import select

from api.core.database import async_session_factory
from api.models.document import Document
from api.repositories.document_chunk import DocumentChunkRepository
from api.services.rag.vector_store import QdrantVectorStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("huce_kms.backfill_metadata")


async def backfill_all_documents(dry_run: bool = False) -> dict[str, int]:
    """Backfill governance metadata for all active indexed documents."""
    vector_store = QdrantVectorStore()
    stats = {"processed": 0, "updated": 0, "failed": 0}

    async with async_session_factory() as session:
        docs = (
            await session.execute(
                select(Document)
                .where(Document.deleted_at.is_(None))
                .order_by(Document.created_at.asc())
            )
        ).scalars().all()
        chunk_repo = DocumentChunkRepository(session)

        for doc in docs:
            stats["processed"] += 1
            meta_updates: dict[str, object] = {"is_deprecated": bool(doc.is_deprecated)}
            delete_keys: list[str] = []

            if doc.doc_number:
                meta_updates["doc_number"] = doc.doc_number
            else:
                delete_keys.append("doc_number")

            if doc.issued_date:
                meta_updates["issued_date"] = doc.issued_date
            else:
                delete_keys.append("issued_date")

            if dry_run:
                logger.info(
                    "[DRY-RUN] doc_id=%s (%s): set=%s, delete=%s",
                    doc.id,
                    doc.title,
                    meta_updates,
                    delete_keys,
                )
                continue

            try:
                chunks = await chunk_repo.get_by_document_id(doc.id)
                for ch in chunks:
                    updated = dict(ch.chunk_metadata or {})
                    updated.update(meta_updates)
                    for k in delete_keys:
                        updated.pop(k, None)
                    if doc.issued_date:
                        ym = re.search(r"(19\d{2}|20\d{2})", doc.issued_date)
                        if ym:
                            yr = ym.group(1)
                            updated["years"] = list(dict.fromkeys([yr, *(updated.get("years") or [])]))[:8]
                    ch.chunk_metadata = updated
                await session.flush()

                await vector_store.update_payload_by_document_id(
                    document_id=doc.id,
                    payload={"is_deprecated": bool(doc.is_deprecated)},
                )
                await vector_store.update_metadata_by_document_id(
                    document_id=doc.id,
                    metadata_updates=meta_updates,
                    delete_keys=delete_keys,
                )
                stats["updated"] += 1
                logger.info("Synced doc_id=%s (%s)", doc.id, doc.title)
            except Exception as exc:
                stats["failed"] += 1
                logger.error(
                    "Backfill failed for doc_id=%s (%s, set=%s, delete=%s): %s",
                    doc.id,
                    doc.title,
                    list(meta_updates.keys()),
                    delete_keys,
                    exc,
                )

        if not dry_run:
            await session.commit()

    await vector_store.close()
    logger.info("Backfill complete: %s", stats)
    return stats


if __name__ == "__main__":
    is_dry = "--dry-run" in sys.argv
    asyncio.run(backfill_all_documents(dry_run=is_dry))
