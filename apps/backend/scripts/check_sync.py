"""Check synchronization between PostgreSQL (documents / document_chunks) and Qdrant.

Usage (run from apps/backend):
    uv run python -m scripts.check_sync
    uv run python -m scripts.check_sync --json
    uv run python -m scripts.check_sync --fix-orphans
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.constants.enums import DocumentStatus
from api.core.config import settings
from api.core.database import async_session_factory
from api.models.document import Document
from api.models.document_chunk import DocumentChunk
from api.services.rag.vector_store import QdrantVectorStore

logger = logging.getLogger("huce_kms.scripts.check_sync")

DEFAULT_SCROLL_LIMIT = 256


@dataclass
class DocDriftItem:
    document_id: str
    title: str
    status: int
    db_chunks: int
    declared_chunk_count: int
    qdrant_points: int


@dataclass
class OrphanVectorItem:
    document_id: str
    qdrant_points: int


@dataclass
class SyncReport:
    collection_name: str
    db_active_documents: int
    db_chunk_count: int
    db_declared_chunk_sum: int
    qdrant_points_count: int
    qdrant_scrolled_points: int
    missing_payload_doc_id_points: int
    missing_or_mismatched_docs: list[DocDriftItem] = field(default_factory=list)
    orphan_qdrant_docs: list[OrphanVectorItem] = field(default_factory=list)
    in_sync: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


async def fetch_db_document_stats(
    session: AsyncSession,
) -> tuple[dict[str, dict[str, Any]], int, int]:
    """Return active non-FAILED document stats, total DB chunk count, and sum(documents.chunk_count)."""
    stmt = (
        select(
            Document.id,
            Document.title,
            Document.status,
            Document.chunk_count,
            func.count(DocumentChunk.id).label("actual_chunks"),
        )
        .outerjoin(DocumentChunk, DocumentChunk.document_id == Document.id)
        .where(
            Document.deleted_at.is_(None),
            Document.status != DocumentStatus.FAILED,
        )
        .group_by(Document.id, Document.title, Document.status, Document.chunk_count)
    )
    rows = (await session.execute(stmt)).all()

    docs: dict[str, dict[str, Any]] = {}
    total_chunks = 0
    declared_sum = 0
    for row in rows:
        doc_id = str(row.id)
        actual_chunks = int(row.actual_chunks or 0)
        declared = int(row.chunk_count or 0)
        docs[doc_id] = {
            "title": row.title,
            "status": int(row.status),
            "declared_chunk_count": declared,
            "db_chunks": actual_chunks,
        }
        total_chunks += actual_chunks
        declared_sum += declared

    return docs, total_chunks, declared_sum


async def scroll_qdrant_document_counts(
    client: Any,
    collection_name: str,
    scroll_limit: int = DEFAULT_SCROLL_LIMIT,
) -> tuple[int, Counter[str], int]:
    """Paginate through Qdrant points using scroll(with_vectors=False) and count points per document_id."""
    collection_info = await client.get_collection(collection_name)
    points_count = int(getattr(collection_info, "points_count", 0) or 0)

    counts: Counter[str] = Counter()
    missing_doc_id_points = 0
    next_offset: Any = None

    while True:
        records, next_offset = await client.scroll(
            collection_name=collection_name,
            limit=scroll_limit,
            offset=next_offset,
            with_payload=["document_id"],
            with_vectors=False,
        )
        if not records:
            break

        for record in records:
            payload = getattr(record, "payload", None) or {}
            doc_id = payload.get("document_id")
            if doc_id is None or str(doc_id).strip() == "":
                missing_doc_id_points += 1
            else:
                counts[str(doc_id)] += 1

        if next_offset is None:
            break

    return points_count, counts, missing_doc_id_points


async def collect_sync_report(
    session: AsyncSession,
    vector_store: QdrantVectorStore,
    scroll_limit: int = DEFAULT_SCROLL_LIMIT,
) -> SyncReport:
    """Compare PostgreSQL chunks against Qdrant vectors and return a SyncReport."""
    db_docs, db_chunk_count, db_declared_chunk_sum = await fetch_db_document_stats(session)

    client = vector_store.get_client()
    qdrant_points_count, qdrant_counts, missing_payload_points = (
        await scroll_qdrant_document_counts(
            client=client,
            collection_name=vector_store.collection_name,
            scroll_limit=scroll_limit,
        )
    )

    missing_or_mismatched: list[DocDriftItem] = []
    for doc_id, info in sorted(db_docs.items()):
        db_chunks = info["db_chunks"]
        declared = info["declared_chunk_count"]
        qdrant_pts = qdrant_counts.get(doc_id, 0)
        if qdrant_pts != db_chunks or declared != db_chunks:
            missing_or_mismatched.append(
                DocDriftItem(
                    document_id=doc_id,
                    title=info["title"],
                    status=info["status"],
                    db_chunks=db_chunks,
                    declared_chunk_count=declared,
                    qdrant_points=qdrant_pts,
                )
            )

    orphan_qdrant_docs: list[OrphanVectorItem] = []
    for doc_id, count in sorted(qdrant_counts.items()):
        if doc_id not in db_docs:
            orphan_qdrant_docs.append(
                OrphanVectorItem(document_id=doc_id, qdrant_points=count)
            )

    scrolled_total = sum(qdrant_counts.values()) + missing_payload_points
    in_sync = (
        db_chunk_count == qdrant_points_count
        and db_declared_chunk_sum == db_chunk_count
        and len(missing_or_mismatched) == 0
        and len(orphan_qdrant_docs) == 0
        and missing_payload_points == 0
    )

    return SyncReport(
        collection_name=vector_store.collection_name,
        db_active_documents=len(db_docs),
        db_chunk_count=db_chunk_count,
        db_declared_chunk_sum=db_declared_chunk_sum,
        qdrant_points_count=qdrant_points_count,
        qdrant_scrolled_points=scrolled_total,
        missing_payload_doc_id_points=missing_payload_points,
        missing_or_mismatched_docs=missing_or_mismatched,
        orphan_qdrant_docs=orphan_qdrant_docs,
        in_sync=in_sync,
    )


async def fix_orphan_vectors(
    vector_store: QdrantVectorStore,
    orphans: list[OrphanVectorItem],
    *,
    auto_confirm: bool = False,
    confirm_fn: Callable[[str], str] = input,
) -> int:
    """Delete orphan Qdrant vectors by document_id after user confirmation.

    Returns the number of orphan document_ids deleted.
    """
    if not orphans:
        return 0

    total_points = sum(item.qdrant_points for item in orphans)
    if not auto_confirm:
        prompt = (
            f"Delete {total_points} orphan vector(s) across {len(orphans)} document_id(s) "
            f"from Qdrant collection '{vector_store.collection_name}'? [y/N]: "
        )
        answer = confirm_fn(prompt).strip().lower()
        if answer not in {"y", "yes"}:
            return 0

    deleted = 0
    for item in orphans:
        await vector_store.delete_by_document_id(item.document_id)
        deleted += 1
    return deleted


def format_report_table(report: SyncReport) -> str:
    """Format SyncReport as a concise human-readable table."""
    status_label = "IN SYNC" if report.in_sync else "DRIFT DETECTED"
    lines = [
        f"=== PostgreSQL <-> Qdrant Sync Check ({status_label}) ===",
        f"Collection                  : {report.collection_name}",
        f"Active DB documents         : {report.db_active_documents}",
        f"DB document_chunks COUNT    : {report.db_chunk_count}",
        f"DB documents.chunk_count SUM: {report.db_declared_chunk_sum}",
        f"Qdrant points_count         : {report.qdrant_points_count}",
        f"Qdrant scrolled points      : {report.qdrant_scrolled_points}",
        f"Qdrant missing document_id  : {report.missing_payload_doc_id_points}",
    ]

    if report.missing_or_mismatched_docs:
        lines.append("")
        lines.append("Documents with missing/mismatched vectors:")
        lines.append(
            f"{'DOCUMENT_ID':<38} {'DB_CHUNKS':>10} {'DECLARED':>10} {'QDRANT':>10}  TITLE"
        )
        lines.append("-" * 90)
        for item in report.missing_or_mismatched_docs:
            title = (item.title[:35] + "...") if len(item.title) > 38 else item.title
            lines.append(
                f"{item.document_id:<38} {item.db_chunks:>10} "
                f"{item.declared_chunk_count:>10} {item.qdrant_points:>10}  {title}"
            )

    if report.orphan_qdrant_docs:
        lines.append("")
        lines.append("Orphan Qdrant vectors (document_id absent/inactive in PostgreSQL):")
        lines.append(f"{'DOCUMENT_ID':<38} {'QDRANT_POINTS':>14}")
        lines.append("-" * 55)
        for orphan in report.orphan_qdrant_docs:
            lines.append(f"{orphan.document_id:<38} {orphan.qdrant_points:>14}")

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Verify synchronization between PostgreSQL chunks and Qdrant vectors."
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output report in JSON format.",
    )
    parser.add_argument(
        "--fix-orphans",
        action="store_true",
        help="Delete orphan vectors in Qdrant whose document_id is absent in PostgreSQL (prompts before deleting).",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip interactive confirmation when --fix-orphans is enabled.",
    )
    parser.add_argument(
        "--scroll-limit",
        type=int,
        default=DEFAULT_SCROLL_LIMIT,
        help=f"Batch size for Qdrant scroll pagination (default: {DEFAULT_SCROLL_LIMIT}).",
    )
    return parser


async def run_cli(args: argparse.Namespace) -> int:
    vector_store = QdrantVectorStore(collection_name=settings.QDRANT_COLLECTION_NAME)
    try:
        async with async_session_factory() as session:
            report = await collect_sync_report(
                session=session,
                vector_store=vector_store,
                scroll_limit=args.scroll_limit,
            )

        deleted_orphans = 0
        if args.fix_orphans and report.orphan_qdrant_docs:
            deleted_orphans = await fix_orphan_vectors(
                vector_store=vector_store,
                orphans=report.orphan_qdrant_docs,
                auto_confirm=args.yes,
            )

        if args.as_json:
            payload = report.to_dict()
            if args.fix_orphans:
                payload["deleted_orphan_document_ids"] = deleted_orphans
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(format_report_table(report))
            if args.fix_orphans:
                print(
                    f"\nOrphan cleanup: deleted {deleted_orphans} orphan document_id(s)."
                )

        return 0 if report.in_sync else 1
    finally:
        await vector_store.close()


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    return asyncio.run(run_cli(args))


if __name__ == "__main__":
    sys.exit(main())
