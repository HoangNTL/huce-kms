from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from api.models.crawl_source import CrawlSource
from api.repositories.base import BaseRepository


class CrawlSourceRepository(BaseRepository[CrawlSource]):
    """Data access and transactional scheduling claims for managed crawl sources."""

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(CrawlSource, session)

    async def list_sources(self, skip: int = 0, limit: int = 100) -> list[CrawlSource]:
        statement = (
            select(CrawlSource)
            .order_by(CrawlSource.created_at.desc())
            .offset(skip)
            .limit(limit)
        )
        result = await self.session.execute(statement)
        return list(result.scalars().all())

    async def get_by_normalized_url(self, url: str) -> CrawlSource | None:
        result = await self.session.execute(
            select(CrawlSource).where(CrawlSource.normalized_url == url)
        )
        return result.scalar_one_or_none()

    async def claim_next_due(
        self,
        *,
        now: datetime,
        lease_seconds: int,
    ) -> CrawlSource | None:
        """Lock and lease one due source; callers commit before doing network work."""
        statement = (
            select(CrawlSource)
            .where(
                CrawlSource.is_active.is_(True),
                CrawlSource.schedule_cron.is_not(None),
                CrawlSource.next_run_at <= now,
                or_(CrawlSource.claimed_until.is_(None), CrawlSource.claimed_until <= now),
            )
            .order_by(CrawlSource.next_run_at, CrawlSource.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        result = await self.session.execute(statement)
        source = result.scalar_one_or_none()
        if source is None:
            return None

        source.claimed_until = now + timedelta(seconds=lease_seconds)
        source.claim_token = uuid4()
        await self.session.flush()
        return source

    async def finish_schedule_claim(
        self,
        source_id: UUID,
        claim_token: UUID,
        *,
        next_run_at: datetime,
        session_id: str | None = None,
    ) -> bool:
        values: dict[str, object] = {
            "next_run_at": next_run_at,
            "claimed_until": None,
            "claim_token": None,
            "last_error": None,
        }
        if session_id is not None:
            values["last_session_id"] = session_id
        result = await self.session.execute(
            update(CrawlSource)
            .where(
                CrawlSource.id == source_id,
                CrawlSource.claim_token == claim_token,
            )
            .values(**values)
        )
        return bool(getattr(result, "rowcount", 0))

    async def extend_schedule_claim(
        self,
        source_id: UUID,
        claim_token: UUID,
        *,
        now: datetime,
        lease_seconds: int,
    ) -> bool:
        result = await self.session.execute(
            update(CrawlSource)
            .where(
                CrawlSource.id == source_id,
                CrawlSource.claim_token == claim_token,
                CrawlSource.claimed_until > now,
            )
            .values(claimed_until=now + timedelta(seconds=lease_seconds))
        )
        return bool(getattr(result, "rowcount", 0))

    async def release_schedule_claim(
        self,
        source_id: UUID,
        claim_token: UUID,
        *,
        retry_at: datetime,
        error_message: str | None = None,
    ) -> None:
        values: dict[str, object] = {
            "next_run_at": retry_at,
            "claimed_until": None,
            "claim_token": None,
        }
        if error_message is not None:
            values["last_error"] = error_message[:2000]
        await self.session.execute(
            update(CrawlSource)
            .where(
                CrawlSource.id == source_id,
                CrawlSource.claim_token == claim_token,
            )
            .values(**values)
        )

    async def record_crawl_result(
        self,
        source_id: UUID,
        *,
        completed_at: datetime,
        error_message: str | None,
    ) -> None:
        await self.session.execute(
            update(CrawlSource)
            .where(CrawlSource.id == source_id)
            .values(
                last_crawled_at=completed_at,
                last_error=error_message[:2000] if error_message else None,
            )
        )
