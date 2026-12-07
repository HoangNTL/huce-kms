from datetime import datetime, timezone
import logging
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import desc, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, noload, selectinload

from api.constants.enums import CrawlItemStatus, CrawlSessionStatus
from api.core.database import async_session_factory
from api.models.crawl_session import CrawlSession, CrawlSessionItem
from api.repositories.base import BaseRepository

logger = logging.getLogger("huce_kms.crawler.repository")


class CrawlSessionRepository(BaseRepository[CrawlSession]):
    """Data access repository for crawl sessions and session items."""

    def __init__(self, session: AsyncSession):
        super().__init__(CrawlSession, session)

    async def create_session(
        self,
        session_id_str: str,
        total_urls: int,
        source_domain: str | None = None,
        started_at: datetime | None = None,
        crawl_options: dict[str, Any] | None = None,
        resumed_from_id: UUID | None = None,
        crawl_source_id: UUID | None = None,
    ) -> CrawlSession:
        """Create and persist a new crawl session in PENDING or IN_PROGRESS state."""
        start_ts = started_at or datetime.now(timezone.utc)
        record = CrawlSession(
            session_id_str=session_id_str,
            status=CrawlSessionStatus.IN_PROGRESS,
            source_domain=source_domain,
            crawl_source_id=crawl_source_id,
            crawl_options=crawl_options or {},
            resumed_from_id=resumed_from_id,
            total_urls=total_urls,
            completed_urls=0,
            successful=0,
            failed=0,
            started_at=start_ts,
            duration_seconds=0.0,
        )
        self.session.add(record)
        await self.session.commit()
        await self.session.refresh(record)
        return record

    async def start_ingestion(self, session_id_str: str) -> bool:
        """Atomically claim a session for background ingestion."""
        now = datetime.now(timezone.utc)
        stmt = (
            update(CrawlSession)
            .where(
                CrawlSession.session_id_str == session_id_str,
                CrawlSession.ingestion_status != "in_progress",
                CrawlSession.status.not_in(
                    [CrawlSessionStatus.PENDING, CrawlSessionStatus.IN_PROGRESS]
                ),
            )
            .values(
                ingestion_status="in_progress",
                ingestion_started_at=now,
                ingestion_completed_at=None,
                ingestion_error=None,
            )
        )
        result = await self.session.execute(stmt)
        await self.session.commit()
        return bool(getattr(result, "rowcount", 0))

    async def complete_ingestion(
        self,
        session_id_str: str,
        status: str,
        error_message: str | None = None,
    ) -> None:
        """Persist the terminal state of a session's ingestion task."""
        stmt = (
            update(CrawlSession)
            .where(CrawlSession.session_id_str == session_id_str)
            .values(
                ingestion_status=status,
                ingestion_completed_at=datetime.now(timezone.utc),
                ingestion_error=error_message,
            )
        )
        await self.session.execute(stmt)
        await self.session.commit()

    @classmethod
    async def recover_interrupted_ingestions(
        cls,
        *,
        session: AsyncSession | None = None,
        now: datetime | None = None,
    ) -> int:
        """Mark background ingestion tasks left active by a process restart."""
        current_time = now or datetime.now(timezone.utc)

        async def _execute(db: AsyncSession) -> int:
            stmt = (
                update(CrawlSession)
                .where(CrawlSession.ingestion_status == "in_progress")
                .values(
                    ingestion_status="interrupted",
                    ingestion_completed_at=current_time,
                    ingestion_error="Interrupted: tiến trình ingestion không còn chạy.",
                )
            )
            result = await db.execute(stmt)
            return int(getattr(result, "rowcount", 0) or 0)

        if session is not None:
            return await _execute(session)

        async with async_session_factory() as db_session:
            recovered = await _execute(db_session)
            await db_session.commit()
            return recovered

    async def increment_progress(
        self,
        session_id_str: str,
        is_success: bool = True,
        is_fail: bool = False,
    ) -> None:
        """Atomically increment completed_urls and success/fail counts."""
        stmt = (
            update(CrawlSession)
            .where(CrawlSession.session_id_str == session_id_str)
            .values(
                completed_urls=CrawlSession.completed_urls + 1,
                successful=CrawlSession.successful + (1 if is_success else 0),
                failed=CrawlSession.failed + (1 if is_fail else 0),
            )
        )
        await self.session.execute(stmt)
        await self.session.commit()

    async def save_item_result(
        self,
        session_id_str: str,
        item_dict: dict[str, Any],
        session_id_uuid: UUID | None = None,
    ) -> CrawlSessionItem | None:
        """Persist a single crawled page item result attached to the session."""
        target_uuid = session_id_uuid
        if not target_uuid:
            session_record = await self.get_by_session_id_str(session_id_str, load_items=False)
            if not session_record:
                logger.warning("Cannot save item: session '%s' not found.", session_id_str)
                return None
            target_uuid = session_record.id

        status_raw = item_dict.get("status", "pending")
        if isinstance(status_raw, CrawlItemStatus):
            item_status = status_raw
        elif isinstance(status_raw, int):
            item_status = CrawlItemStatus(status_raw)
        else:
            item_status = CrawlItemStatus.from_str(str(status_raw))

        page_hash = item_dict.get("page_hash")
        if not page_hash and item_dict.get("artifact_dir"):
            page_hash = Path(str(item_dict["artifact_dir"])).name
        if not page_hash and item_dict.get("url"):
            from api.services.crawler.deduplicator import Deduplicator
            page_hash = Deduplicator.hash_url(str(item_dict["url"]))

        item = CrawlSessionItem(
            session_id=target_uuid,
            url=str(item_dict.get("url", "")),
            title=item_dict.get("title"),
            page_hash=page_hash,
            status=item_status,
            duration_seconds=float(item_dict.get("duration_seconds") or 0.0),
            pdf_count=int(item_dict.get("pdf_count") or 0),
            image_count=int(item_dict.get("image_count") or 0),
            is_ingested=bool(item_dict.get("is_ingested", False)),
            ingested_at=item_dict.get("ingested_at"),
            errors=item_dict.get("errors") or [],
        )
        self.session.add(item)
        await self.session.commit()
        await self.session.refresh(item)
        return item

    async def complete_session(
        self,
        session_id_str: str,
        status: CrawlSessionStatus,
        duration_seconds: float,
        error_message: str | None = None,
    ) -> None:
        """Mark a crawl session completed, cancelled, or failed."""
        now = datetime.now(timezone.utc)
        stmt = (
            update(CrawlSession)
            .where(CrawlSession.session_id_str == session_id_str)
            .values(
                status=status,
                completed_at=now,
                duration_seconds=duration_seconds,
                error_message=error_message,
            )
        )
        await self.session.execute(stmt)
        await self.session.commit()

    async def get_active_session(self) -> CrawlSession | None:
        """Find any currently running or pending crawl session."""
        stmt = (
            select(CrawlSession)
            .options(noload(CrawlSession.items))
            .where(CrawlSession.status.in_([CrawlSessionStatus.PENDING, CrawlSessionStatus.IN_PROGRESS]))
            .order_by(desc(CrawlSession.started_at))
            .limit(1)
        )
        res = await self.session.execute(stmt)
        return res.scalar_one_or_none()

    async def get_by_session_id_str(
        self,
        session_id_str: str,
        load_items: bool = True,
    ) -> CrawlSession | None:
        """Retrieve crawl session by human-readable string identifier."""
        stmt = select(CrawlSession).where(CrawlSession.session_id_str == session_id_str)
        if load_items:
            stmt = stmt.options(selectinload(CrawlSession.items))
        else:
            stmt = stmt.options(noload(CrawlSession.items))
        res = await self.session.execute(stmt)
        return res.scalar_one_or_none()

    async def list_sessions(self, limit: int = 20) -> list[CrawlSession]:
        """List past crawl sessions sorted by start time."""
        stmt = (
            select(CrawlSession)
            .options(
                selectinload(CrawlSession.items).load_only(
                    CrawlSessionItem.id,
                    CrawlSessionItem.session_id,
                    CrawlSessionItem.url,
                    CrawlSessionItem.status,
                )
            )
            .order_by(desc(CrawlSession.started_at))
            .limit(limit)
        )
        res = await self.session.execute(stmt)
        return list(res.scalars().all())

    @classmethod
    async def recover_interrupted_sessions(
        cls,
        *,
        active_session_ids: set[str] | None = None,
        now: datetime | None = None,
        session: AsyncSession | None = None,
    ) -> int:
        """Mark PENDING/IN_PROGRESS crawl sessions with no live background task as INTERRUPTED.

        Idempotent: re-running after recovery updates 0 rows.
        Backward-compatible with `await CrawlSessionRepository.recover_interrupted_sessions()`.
        """
        from api.services.crawler.task_manager import crawl_task_manager

        current_time = now or datetime.now(timezone.utc)
        explicit_active_ids = (
            set(active_session_ids)
            if active_session_ids is not None
            else crawl_task_manager.get_active_session_ids()
        )

        async def _execute(db: AsyncSession) -> int:
            candidate_stmt = select(CrawlSession.id, CrawlSession.session_id_str).where(
                CrawlSession.status.in_(
                    [CrawlSessionStatus.PENDING, CrawlSessionStatus.IN_PROGRESS]
                )
            )
            rows = (await db.execute(candidate_stmt)).all()
            if not rows:
                return 0

            stale_uuids: list[UUID] = []
            skipped_active = 0
            for sess_uuid, sess_id_str in rows:
                if sess_id_str in explicit_active_ids or (
                    active_session_ids is None and crawl_task_manager.is_active(sess_id_str)
                ):
                    skipped_active += 1
                    continue
                stale_uuids.append(sess_uuid)

            if skipped_active > 0:
                logger.info(
                    "Skipped %d active crawl session(s) during interrupted-session recovery.",
                    skipped_active,
                )

            if not stale_uuids:
                return 0

            update_stmt = (
                update(CrawlSession)
                .where(
                    CrawlSession.id.in_(stale_uuids),
                    CrawlSession.status.in_(
                        [CrawlSessionStatus.PENDING, CrawlSessionStatus.IN_PROGRESS]
                    ),
                )
                .values(
                    status=CrawlSessionStatus.INTERRUPTED,
                    error_message="Interrupted/timeout: tiến trình crawler không còn chạy.",
                    completed_at=current_time,
                )
            )
            res = await db.execute(update_stmt)
            recovered = int(getattr(res, "rowcount", 0) or 0)
            if recovered > 0:
                logger.warning(
                    "Recovered %d interrupted crawl session(s) -> INTERRUPTED.",
                    recovered,
                )
            return recovered

        if session is not None:
            return await _execute(session)

        async with async_session_factory() as db_session:
            recovered = await _execute(db_session)
            await db_session.commit()
            return recovered
