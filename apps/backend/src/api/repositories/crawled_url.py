import hashlib
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from api.models.crawled_url import CrawledUrl
from api.repositories.base import BaseRepository
from api.services.crawler.deduplicator import Deduplicator


class CrawledUrlRepository(BaseRepository[CrawledUrl]):
    """Persists source validators and content metadata for conditional crawling."""

    def __init__(self, session: AsyncSession):
        super().__init__(CrawledUrl, session)

    @staticmethod
    def _identity(url: str) -> tuple[str, str]:
        normalized_url = Deduplicator.canonicalize_url(url)
        url_hash = hashlib.sha256(normalized_url.encode("utf-8")).hexdigest()
        return normalized_url, url_hash

    async def get_conditional_headers(self, url: str) -> dict[str, str]:
        """Return validators available for an If-None-Match/If-Modified-Since request."""
        _, url_hash = self._identity(url)
        stmt = select(
            CrawledUrl.etag,
            CrawledUrl.last_modified,
            CrawledUrl.final_url,
        ).where(CrawledUrl.url_hash == url_hash)
        row = (await self.session.execute(stmt)).one_or_none()
        if row is None:
            return {}
        headers: dict[str, str] = {}
        if row.etag:
            headers["etag"] = row.etag
        if row.last_modified:
            headers["last_modified"] = row.last_modified
        if headers:
            headers["validator_url"] = row.final_url
        return headers

    async def get_conditional_headers_for_urls(self, urls: list[str]) -> dict[str, dict[str, str]]:
        """Load validators for a batch with one query, keyed by each supplied URL."""
        urls_by_hash: dict[str, list[str]] = {}
        for url in urls:
            _, url_hash = self._identity(url)
            urls_by_hash.setdefault(url_hash, []).append(url)
        if not urls_by_hash:
            return {}
        stmt = select(
            CrawledUrl.url_hash,
            CrawledUrl.etag,
            CrawledUrl.last_modified,
            CrawledUrl.final_url,
        ).where(CrawledUrl.url_hash.in_(urls_by_hash))
        result = await self.session.execute(stmt)
        headers_by_url: dict[str, dict[str, str]] = {}
        for url_hash, etag, last_modified, final_url in result.all():
            headers: dict[str, str] = {}
            if etag:
                headers["etag"] = etag
            if last_modified:
                headers["last_modified"] = last_modified
            if headers:
                headers["validator_url"] = final_url
                for url in urls_by_hash.get(url_hash, ()):
                    headers_by_url[url] = dict(headers)
        return headers_by_url

    async def record_success(
        self,
        *,
        url: str,
        final_url: str,
        etag: str | None,
        last_modified: str | None,
        content_hash: str,
        page_hash: str,
        status_code: int,
    ) -> None:
        """Insert or refresh crawl metadata after a complete 200 response."""
        normalized_url, url_hash = self._identity(url)
        now = datetime.now(UTC)
        stmt = insert(CrawledUrl).values(
            normalized_url=normalized_url,
            url_hash=url_hash,
            source_url=url,
            final_url=final_url,
            etag=etag,
            last_modified=last_modified,
            content_hash=content_hash,
            page_hash=page_hash,
            last_status_code=status_code,
            last_crawled_at=now,
            last_checked_at=now,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[CrawledUrl.url_hash],
            set_={
                "normalized_url": stmt.excluded.normalized_url,
                "source_url": stmt.excluded.source_url,
                "final_url": stmt.excluded.final_url,
                "etag": stmt.excluded.etag,
                "last_modified": stmt.excluded.last_modified,
                "content_hash": stmt.excluded.content_hash,
                "page_hash": stmt.excluded.page_hash,
                "last_status_code": stmt.excluded.last_status_code,
                "last_crawled_at": now,
                "last_checked_at": now,
                "updated_at": now,
            }
        )
        await self.session.execute(stmt)
        await self.session.flush()

    async def record_not_modified(
        self,
        *,
        url: str,
        final_url: str,
        etag: str | None,
        last_modified: str | None,
        status_code: int = 304,
    ) -> None:
        """Refresh check time while retaining content metadata after a 304 response."""
        _, url_hash = self._identity(url)
        now = datetime.now(UTC)
        stmt = (
            update(CrawledUrl)
            .where(CrawledUrl.url_hash == url_hash)
            .values(
                final_url=final_url,
                etag=func.coalesce(etag, CrawledUrl.etag),
                last_modified=func.coalesce(last_modified, CrawledUrl.last_modified),
                last_status_code=status_code,
                last_checked_at=now,
                updated_at=now,
            )
        )
        await self.session.execute(stmt)
        await self.session.flush()
