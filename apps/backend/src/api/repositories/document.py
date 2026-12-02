import logging
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from api.constants.enums import DocumentStatus
from api.core.config import settings
from api.core.database import async_session_factory
from api.models.document import Document
from api.repositories.base import BaseRepository

logger = logging.getLogger("huce_kms.repositories.document")

STUCK_DOCUMENT_ERROR_MESSAGE = "Interrupted/timeout, cần re-index"


class DocumentRepository(BaseRepository[Document]):
    """Repository handling database operations for Document entity."""

    def __init__(self, session: AsyncSession):
        super().__init__(Document, session)

    async def get_by_id(self, id: UUID, include_deleted: bool = False) -> Document | None:
        """Fetch document by ID, excluding soft-deleted documents unless requested."""
        doc = await super().get_by_id(id)
        if doc and not include_deleted and doc.deleted_at is not None:
            return None
        return doc

    async def is_active(self, document_id: UUID) -> bool:
        """Query PostgreSQL directly to confirm document exists and is not soft-deleted."""
        stmt = select(Document.id).where(Document.id == document_id, Document.deleted_at.is_(None))
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none() is not None

    async def get_by_file_hash(self, file_hash: str) -> Document | None:
        stmt = (
            select(Document)
            .options(selectinload(Document.category))
            .where(Document.file_hash == file_hash, Document.deleted_at.is_(None))
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_source_url(self, source_url: str) -> list[Document]:
        """Fetch active documents crawled from a specific source URL."""
        stmt = (
            select(Document)
            .options(selectinload(Document.category))
            .where(Document.source_url == source_url, Document.deleted_at.is_(None))
            .order_by(Document.created_at.desc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_with_category(self, document_id: UUID, include_deleted: bool = False) -> Document | None:
        stmt = (
            select(Document)
            .options(selectinload(Document.category))
            .where(Document.id == document_id)
        )
        if not include_deleted:
            stmt = stmt.where(Document.deleted_at.is_(None))
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_with_chunks(self, document_id: UUID, include_deleted: bool = False) -> Document | None:
        stmt = (
            select(Document)
            .options(
                selectinload(Document.category),
                selectinload(Document.chunks),
            )
            .where(Document.id == document_id)
        )
        if not include_deleted:
            stmt = stmt.where(Document.deleted_at.is_(None))
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def search_with_count(
        self,
        skip: int = 0,
        limit: int = 10,
        category_id: UUID | None = None,
        status: str | None = None,
        query: str | None = None,
        include_deleted: bool = False,
    ) -> tuple[Sequence[Document], int]:
        """Search documents with optional filters and pagination."""
        count_stmt = select(func.count(Document.id))
        data_stmt = (
            select(Document)
            .options(selectinload(Document.category))
            .offset(skip)
            .limit(limit)
            .order_by(Document.id.desc())
        )

        filters = []
        if not include_deleted:
            filters.append(Document.deleted_at.is_(None))
        if category_id is not None:
            filters.append(Document.category_id == category_id)
        if status is not None:
            if isinstance(status, int):
                filters.append(Document.status == status)
            elif isinstance(status, str):
                s = status.strip()
                if s and s.lower() != "all":
                    if s.isdigit():
                        filters.append(Document.status == int(s))
                    else:
                        filters.append(Document.status == DocumentStatus.from_str(s))
        if query:
            filters.append(
                or_(
                    Document.title.ilike(f"%{query}%"),
                    Document.file_name.ilike(f"%{query}%"),
                )
            )

        for f in filters:
            count_stmt = count_stmt.where(f)
            data_stmt = data_stmt.where(f)

        count_result = await self.session.execute(count_stmt)
        total = count_result.scalar_one()

        data_result = await self.session.execute(data_stmt)
        documents = data_result.scalars().all()

        return documents, total

    @classmethod
    async def recover_interrupted_documents(
        cls,
        *,
        stuck_minutes: int | None = None,
        active_document_ids: set[UUID] | None = None,
        now: datetime | None = None,
        session: AsyncSession | None = None,
    ) -> int:
        """Mark documents stuck in PROCESSING past STUCK_MINUTES as FAILED, skipping active tasks.

        Idempotent: re-running after recovery updates 0 rows.
        Backward-compatible with `await DocumentRepository.recover_interrupted_documents()`.
        """
        from api.services.document_worker import (
            get_active_indexing_document_ids,
            is_document_indexing_active,
        )

        effective_stuck_minutes = (
            settings.STUCK_MINUTES if stuck_minutes is None else stuck_minutes
        )
        current_time = now or datetime.now(UTC)
        cutoff = current_time - timedelta(minutes=effective_stuck_minutes)
        explicit_active_ids = (
            set(active_document_ids)
            if active_document_ids is not None
            else get_active_indexing_document_ids()
        )

        async def _execute(db: AsyncSession) -> int:
            conditions = [
                Document.status == DocumentStatus.PROCESSING,
                Document.deleted_at.is_(None),
            ]
            if effective_stuck_minutes > 0:
                conditions.append(Document.updated_at < cutoff)

            candidate_stmt = select(Document.id).where(*conditions)
            candidate_ids = list((await db.execute(candidate_stmt)).scalars().all())
            if not candidate_ids:
                return 0

            stale_ids: list[UUID] = []
            skipped_active = 0
            for doc_id in candidate_ids:
                if doc_id in explicit_active_ids or (
                    active_document_ids is None and is_document_indexing_active(doc_id)
                ):
                    skipped_active += 1
                    continue
                stale_ids.append(doc_id)

            if skipped_active > 0:
                logger.info(
                    "Skipped %d active PROCESSING document(s) during stuck-task recovery.",
                    skipped_active,
                )

            if not stale_ids:
                return 0

            update_stmt = (
                update(Document)
                .where(
                    Document.id.in_(stale_ids),
                    Document.status == DocumentStatus.PROCESSING,
                )
                .values(
                    status=DocumentStatus.FAILED,
                    error_message=STUCK_DOCUMENT_ERROR_MESSAGE,
                )
            )
            res = await db.execute(update_stmt)
            recovered = int(getattr(res, "rowcount", 0) or 0)
            if recovered > 0:
                logger.warning(
                    "Recovered %d stuck PROCESSING document(s) (threshold=%d min) -> FAILED.",
                    recovered,
                    effective_stuck_minutes,
                )
            return recovered

        if session is not None:
            return await _execute(session)

        async with async_session_factory() as db_session:
            recovered = await _execute(db_session)
            await db_session.commit()
            return recovered
