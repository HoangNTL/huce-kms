import hashlib
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import SmallInteger, case, cast, desc, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from api.constants.enums import ReviewQueueStatus
from api.models.crawl_queue_item import CrawlQueueItem
from api.repositories.base import BaseRepository
from api.services.crawler.discovery.schemas import DiscoveredItem
from api.services.crawler.discovery.url_normalizer import UrlNormalizer

logger = logging.getLogger("huce_kms.crawler.queue_repository")


class CrawlQueueItemRepository(BaseRepository[CrawlQueueItem]):
    """Data access for discovered and approved crawl queue URLs."""

    def __init__(self, session: AsyncSession):
        super().__init__(CrawlQueueItem, session)
        self.normalizer = UrlNormalizer()

    @staticmethod
    def _url_hash(url: str) -> str:
        return hashlib.sha256(url.encode("utf-8")).hexdigest()

    async def has_items(self) -> bool:
        stmt = select(CrawlQueueItem.id).limit(1)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none() is not None

    async def save_discovered_batch(
        self,
        batch_key: str,
        source_url: str,
        items: list[DiscoveredItem],
    ) -> int:
        """Insert or refresh discovered URLs while preserving already-approved state."""
        now = datetime.now(UTC)
        rows: list[dict[str, Any]] = []
        seen_hashes: set[str] = set()
        for item in items:
            normalized_url = self.normalizer.normalize(item.url)
            if normalized_url is None:
                logger.warning("Skipping disallowed discovered queue URL: %r", item.url)
                continue
            url_hash = self._url_hash(normalized_url)
            if url_hash in seen_hashes:
                continue
            seen_hashes.add(url_hash)
            rows.append(
                {
                    "batch_key": batch_key[:100],
                    "source_url": source_url[:1000],
                    "url": item.url[:1000],
                    "normalized_url": normalized_url[:1000],
                    "url_hash": url_hash,
                    "title": item.title[:500],
                    "published_at": item.published_at[:100] if item.published_at is not None else None,
                    "summary": item.summary,
                    "thumbnail_url": item.thumbnail_url[:1000] if item.thumbnail_url is not None else None,
                    "status": ReviewQueueStatus.PENDING,
                    "discovered_at": now,
                }
            )

        if not rows:
            return 0

        insert_stmt = insert(CrawlQueueItem).values(rows)
        is_non_pending = CrawlQueueItem.status != ReviewQueueStatus.PENDING
        stmt = insert_stmt.on_conflict_do_update(
            index_elements=[CrawlQueueItem.url_hash],
            set_={
                "batch_key": insert_stmt.excluded.batch_key,
                "source_url": insert_stmt.excluded.source_url,
                "url": insert_stmt.excluded.url,
                "normalized_url": insert_stmt.excluded.normalized_url,
                "title": insert_stmt.excluded.title,
                "published_at": insert_stmt.excluded.published_at,
                "summary": insert_stmt.excluded.summary,
                "thumbnail_url": insert_stmt.excluded.thumbnail_url,
                "status": case(
                    (is_non_pending, CrawlQueueItem.status),
                    else_=cast(ReviewQueueStatus.PENDING.value, SmallInteger),
                ),
                "approved_at": case(
                    (is_non_pending, CrawlQueueItem.approved_at),
                    else_=None,
                ),
                "discovered_at": insert_stmt.excluded.discovered_at,
                "updated_at": now,
            },
        )
        result = await self.session.execute(stmt)
        await self.session.flush()
        return int(getattr(result, "rowcount", 0) or 0)

    async def get_batch_summaries(self, limit: int = 10) -> list[dict[str, Any]]:
        stmt = (
            select(
                CrawlQueueItem.batch_key,
                CrawlQueueItem.source_url,
                func.count(CrawlQueueItem.id),
                func.max(CrawlQueueItem.discovered_at),
            )
            .group_by(CrawlQueueItem.batch_key, CrawlQueueItem.source_url)
            .order_by(desc(func.max(CrawlQueueItem.discovered_at)))
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return [
            {
                "filename": batch_key,
                "source_url": source_url,
                "total": total,
                "created_at": discovered_at.timestamp(),
            }
            for batch_key, source_url, total, discovered_at in result.all()
        ]

    async def get_approved_urls(self) -> list[str]:
        stmt = (
            select(CrawlQueueItem.url)
            .where(CrawlQueueItem.status == ReviewQueueStatus.APPROVED)
            .order_by(CrawlQueueItem.created_at, CrawlQueueItem.id)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def approve_items(
        self,
        batch_key: str | None,
        approved_urls: list[str] | None = None,
        approve_all: bool = False,
    ) -> list[str]:
        if batch_key is None:
            batch_stmt = (
                select(CrawlQueueItem.batch_key)
                .order_by(desc(CrawlQueueItem.discovered_at))
                .limit(1)
            )
            batch_key = (await self.session.execute(batch_stmt)).scalar_one_or_none()
        if batch_key is None:
            return await self.get_approved_urls()

        conditions = [CrawlQueueItem.batch_key == batch_key]
        if not approve_all:
            url_hashes = {
                self._url_hash(normalized_url)
                for url in approved_urls or []
                if (normalized_url := self.normalizer.normalize(url)) is not None
            }
            if not url_hashes:
                return await self.get_approved_urls()
            conditions.append(CrawlQueueItem.url_hash.in_(url_hashes))

        stmt = (
            update(CrawlQueueItem)
            .where(*conditions)
            .values(
                status=ReviewQueueStatus.APPROVED,
                approved_at=datetime.now(UTC),
            )
        )
        await self.session.execute(stmt)
        await self.session.flush()
        return await self.get_approved_urls()

    async def approve_urls(self, urls: list[str]) -> None:
        """Restore legacy approved URLs after normalizing them against imported discoveries."""
        url_hashes = {
            self._url_hash(normalized_url)
            for url in urls
            if (normalized_url := self.normalizer.normalize(url)) is not None
        }
        if not url_hashes:
            return
        stmt = (
            update(CrawlQueueItem)
            .where(CrawlQueueItem.url_hash.in_(url_hashes))
            .values(
                status=ReviewQueueStatus.APPROVED,
                approved_at=datetime.now(UTC),
            )
        )
        await self.session.execute(stmt)
        await self.session.flush()

    async def save_legacy_approved_urls(self, urls: list[str]) -> None:
        """Create placeholder rows for approved URLs missing from legacy discovery files."""
        now = datetime.now(UTC)
        rows: list[dict[str, Any]] = []
        for url in urls:
            normalized_url = self.normalizer.normalize(url)
            if normalized_url is None:
                logger.warning("Skipping disallowed legacy approved queue URL: %r", url)
                continue
            rows.append(
                {
                    "batch_key": "legacy-approved.json",
                    "source_url": normalized_url,
                    "url": url,
                    "normalized_url": normalized_url,
                    "url_hash": self._url_hash(normalized_url),
                    "title": url[:500],
                    "status": ReviewQueueStatus.APPROVED,
                    "discovered_at": now,
                    "approved_at": now,
                }
            )
        if not rows:
            return
        stmt = insert(CrawlQueueItem).values(rows).on_conflict_do_nothing(
            index_elements=[CrawlQueueItem.url_hash]
        )
        await self.session.execute(stmt)
        await self.session.flush()

    async def remove_approved_url(self, url: str) -> list[str]:
        normalized_url = self.normalizer.normalize(url)
        if normalized_url is not None:
            stmt = (
                update(CrawlQueueItem)
                .where(
                    CrawlQueueItem.url_hash == self._url_hash(normalized_url),
                    CrawlQueueItem.status == ReviewQueueStatus.APPROVED,
                )
                .values(status=ReviewQueueStatus.REJECTED, approved_at=None)
            )
            await self.session.execute(stmt)
            await self.session.flush()
        return await self.get_approved_urls()

    async def clear_approved_items(self) -> None:
        stmt = (
            update(CrawlQueueItem)
            .where(CrawlQueueItem.status == ReviewQueueStatus.APPROVED)
            .values(status=ReviewQueueStatus.REJECTED, approved_at=None)
        )
        await self.session.execute(stmt)
        await self.session.flush()

    async def mark_crawled(self, url: str) -> None:
        normalized_url = self.normalizer.normalize(url)
        if normalized_url is None:
            return
        stmt = (
            update(CrawlQueueItem)
            .where(
                CrawlQueueItem.url_hash == self._url_hash(normalized_url),
                CrawlQueueItem.status == ReviewQueueStatus.APPROVED,
            )
            .values(status=ReviewQueueStatus.CRAWLED)
        )
        await self.session.execute(stmt)
        await self.session.flush()
