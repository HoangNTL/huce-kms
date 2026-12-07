import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from api.core.config import settings
from api.core.database import async_session_factory
from api.core.exceptions import ConflictException
from api.repositories.crawl_session import CrawlSessionRepository
from api.repositories.crawl_source import CrawlSourceRepository
from api.schemas.crawler import StartQueueResponse
from api.services.crawler.cron import next_cron_run
from api.services.crawler.service import CrawlerService
from api.services.crawler.task_manager import crawl_task_manager

logger = logging.getLogger("huce_kms.crawler.scheduler")


@dataclass(frozen=True, slots=True)
class ClaimedSource:
    id: UUID
    claim_token: UUID
    name: str
    url: str
    crawl_depth: int
    schedule_cron: str


class CrawlScheduler:
    """Poll due managed sources and dispatch them using PostgreSQL leased claims."""

    def __init__(
        self,
        *,
        poll_seconds: float | None = None,
        lease_seconds: int | None = None,
        retry_seconds: int = 60,
    ) -> None:
        self.poll_seconds = poll_seconds or settings.CRAWLER_SCHEDULER_POLL_SECONDS
        self.lease_seconds = lease_seconds or settings.CRAWLER_SCHEDULER_LEASE_SECONDS
        self.retry_seconds = retry_seconds

    async def run(self) -> None:
        logger.info("Crawler scheduler started (poll=%ss).", self.poll_seconds)
        try:
            while True:
                try:
                    dispatched = await self.dispatch_one_due_source()
                except Exception:
                    logger.exception("Crawler scheduler dispatch cycle failed.")
                    dispatched = False
                if not dispatched:
                    await asyncio.sleep(self.poll_seconds)
        except asyncio.CancelledError:
            logger.info("Crawler scheduler stopped.")
            raise

    async def _claim_source(self, now: datetime) -> ClaimedSource | None:
        async with async_session_factory() as session:
            repository = CrawlSourceRepository(session)
            source = await repository.claim_next_due(
                now=now,
                lease_seconds=self.lease_seconds,
            )
            if source is None:
                return None
            if source.claim_token is None:
                raise RuntimeError("Claimed crawl source has no lease token.")
            claimed = ClaimedSource(
                id=source.id,
                claim_token=source.claim_token,
                name=source.name,
                url=source.url,
                crawl_depth=source.crawl_depth,
                schedule_cron=source.schedule_cron or "",
            )
            await session.commit()
            return claimed

    async def _finish_claim(
        self,
        source: ClaimedSource,
        *,
        now: datetime,
        session_id: str | None,
    ) -> None:
        async with async_session_factory() as session:
            finished = await CrawlSourceRepository(session).finish_schedule_claim(
                source.id,
                source.claim_token,
                next_run_at=next_cron_run(source.schedule_cron, now),
                session_id=session_id,
            )
            await session.commit()
        if not finished:
            raise RuntimeError(f"Lost scheduling lease for crawl source '{source.id}'.")

    async def _renew_claim(self, source_id: UUID, claim_token: UUID) -> None:
        interval = max(1.0, self.lease_seconds / 3)
        while True:
            await asyncio.sleep(interval)
            now = datetime.now(UTC)
            async with async_session_factory() as session:
                renewed = await CrawlSourceRepository(session).extend_schedule_claim(
                    source_id,
                    claim_token,
                    now=now,
                    lease_seconds=self.lease_seconds,
                )
                await session.commit()
            if not renewed:
                raise RuntimeError(f"Lost scheduling lease for crawl source '{source_id}'.")

    async def _release_claim(
        self,
        source_id: UUID,
        claim_token: UUID,
        *,
        now: datetime,
        error_message: str | None = None,
    ) -> None:
        async with async_session_factory() as session:
            await CrawlSourceRepository(session).release_schedule_claim(
                source_id,
                claim_token,
                retry_at=now + timedelta(seconds=self.retry_seconds),
                error_message=error_message,
            )
            await session.commit()

    async def dispatch_one_due_source(self) -> bool:
        """Claim and dispatch at most one source; return whether a claim was made."""
        if crawl_task_manager.get_active_session_id() is not None:
            return False

        now = datetime.now(UTC)
        source = await self._claim_source(now)
        if source is None:
            return False

        async def _dispatch() -> StartQueueResponse | None:
            async with async_session_factory() as session:
                session_repository = CrawlSessionRepository(session)
                service = CrawlerService(session_repo=session_repository)
                return await service.start_scheduled_crawl(
                    source_id=source.id,
                    source_url=source.url,
                    crawl_depth=source.crawl_depth,
                )

        dispatch_task = asyncio.create_task(_dispatch())
        lease_task = asyncio.create_task(
            self._renew_claim(source.id, source.claim_token)
        )
        try:
            done, _ = await asyncio.wait(
                {dispatch_task, lease_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if lease_task in done and not dispatch_task.done():
                await lease_task
                raise RuntimeError("The scheduled crawl claim lease was lost.")
            started = await dispatch_task
            lease_task.cancel()
            with suppress(asyncio.CancelledError):
                await lease_task
            await self._finish_claim(
                source,
                now=datetime.now(UTC),
                session_id=started.session_id if started else None,
            )
            if started is None:
                async with async_session_factory() as result_session:
                    await CrawlSourceRepository(result_session).record_crawl_result(
                        source.id,
                        completed_at=datetime.now(UTC),
                        error_message=None,
                    )
                    await result_session.commit()
                logger.info("Scheduled source '%s' discovered no new URLs.", source.name)
            else:
                logger.info(
                    "Dispatched scheduled source '%s' as session '%s' (%d URLs).",
                    source.name,
                    started.session_id,
                    started.total_urls,
                )
        except asyncio.CancelledError:
            dispatch_task.cancel()
            lease_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await dispatch_task
            with suppress(asyncio.CancelledError, Exception):
                await lease_task
            try:
                await self._release_claim(
                    source.id,
                    source.claim_token,
                    now=datetime.now(UTC),
                    error_message="Scheduler shutdown interrupted source dispatch.",
                )
            except Exception:
                logger.exception("Could not release crawl source lease during shutdown.")
            raise
        except ConflictException as exc:
            dispatch_task.cancel()
            lease_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await dispatch_task
            with suppress(asyncio.CancelledError, Exception):
                await lease_task
            logger.info(
                "Deferring scheduled source '%s' because another crawl is active: %s",
                source.name,
                exc.message,
            )
            try:
                await self._release_claim(
                    source.id,
                    source.claim_token,
                    now=datetime.now(UTC),
                    error_message=None,
                )
            except Exception:
                logger.exception("Could not release deferred crawl source lease.")
            return False
        except Exception as exc:
            dispatch_task.cancel()
            lease_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await dispatch_task
            with suppress(asyncio.CancelledError, Exception):
                await lease_task
            logger.exception("Could not dispatch scheduled source '%s'.", source.name)
            try:
                await self._release_claim(
                    source.id,
                    source.claim_token,
                    now=datetime.now(UTC),
                    error_message=str(exc),
                )
            except Exception:
                logger.exception("Could not release failed crawl source lease.")
        return True
