from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from api.core.exceptions import BadRequestException
from api.models.crawl_source import CrawlSource
from api.schemas.crawl_source import CrawlSourceCreate, CrawlSourceUpdate
from api.services.crawler.discovery.schemas import DiscoveredItem, DiscoveryResult
from api.services.crawler.discovery.url_normalizer import UrlNormalizer
from api.services.crawler.service import CrawlerService
from api.services.crawler.source_service import CrawlSourceService


class FakeCrawlSessionRepository:
    def __init__(self) -> None:
        self.created: dict[str, object] | None = None
        self.session = SimpleNamespace(commit=AsyncMock())

    async def get_active_session(self):
        return None

    async def create_session(self, **kwargs):
        self.created = kwargs
        return SimpleNamespace(id=uuid4())


class FakeDiscoveryEngine:
    def __init__(self) -> None:
        self.normalizer = UrlNormalizer(allowed_domains=["huce.edu.vn"])
        self.calls: list[str] = []
        self.closed = False

    async def discover(self, url: str, max_items: int):
        self.calls.append(url)
        candidates = {
            "https://huce.edu.vn/": [
                "https://huce.edu.vn/news/1",
                "https://huce.edu.vn/news/2",
            ],
            "https://huce.edu.vn/news/1": [
                "https://huce.edu.vn/news/1/details",
                "https://huce.edu.vn/",
            ],
            "https://huce.edu.vn/news/2": ["https://huce.edu.vn/news/2/details"],
        }.get(url, [])
        return DiscoveryResult(
            source_url=url,
            total_discovered=min(len(candidates), max_items),
            items=[
                DiscoveredItem(url=item, title=item)
                for item in candidates[:max_items]
            ],
        )

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_scheduled_crawl_depth_discovers_additional_levels_without_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    discovery = FakeDiscoveryEngine()
    monkeypatch.setattr(
        "api.services.crawler.service.DiscoveryEngine",
        lambda: discovery,
    )
    repository = FakeCrawlSessionRepository()
    service = CrawlerService(session_repo=repository)
    service._launch_background_crawl = lambda **kwargs: None

    result = await service.start_scheduled_crawl(
        source_id=uuid4(),
        source_url="https://huce.edu.vn/",
        crawl_depth=2,
    )

    assert result is not None
    assert result.total_urls == 4
    assert discovery.calls == [
        "https://huce.edu.vn/",
        "https://huce.edu.vn/news/1",
        "https://huce.edu.vn/news/2",
    ]
    assert repository.created is not None
    assert repository.created["crawl_options"]["clear_queue"] is False
    assert repository.created["crawl_source_id"]
    assert len(repository.created["crawl_options"]["urls"]) == 4
    assert discovery.closed


@pytest.mark.asyncio
async def test_scheduled_crawl_respects_session_url_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    discovery = FakeDiscoveryEngine()
    monkeypatch.setattr(
        "api.services.crawler.service.DiscoveryEngine",
        lambda: discovery,
    )
    monkeypatch.setattr("api.services.crawler.service.settings.CRAWLER_MAX_URLS_PER_SESSION", 1)
    service = CrawlerService(session_repo=FakeCrawlSessionRepository())
    service._launch_background_crawl = lambda **kwargs: None

    result = await service.start_scheduled_crawl(
        source_id=uuid4(),
        source_url="https://huce.edu.vn/",
        crawl_depth=3,
    )

    assert result is not None
    assert result.total_urls == 1
    assert discovery.calls == ["https://huce.edu.vn/"]


class FakeSourceRepository:
    def __init__(self, source: CrawlSource | None = None) -> None:
        self.source = source
        self.deleted = False

    async def get_by_normalized_url(self, url: str):
        return None

    async def get_by_id(self, source_id):
        return self.source if self.source and self.source.id == source_id else None

    async def create(self, source):
        self.source = source
        return source

    async def update(self, source):
        return source

    async def delete(self, source):
        self.deleted = True


@pytest.mark.asyncio
async def test_source_service_normalizes_allowed_url_and_computes_first_run() -> None:
    repository = FakeSourceRepository()
    service = CrawlSourceService(
        repository,  # type: ignore[arg-type]
        normalizer=UrlNormalizer(allowed_domains=["huce.edu.vn"]),
    )

    source = await service.create_source(
        CrawlSourceCreate(
            name=" HUCE ",
            url="https://huce.edu.vn/news/?utm_source=test",
            schedule_cron="  0  2 * * * ",
        )
    )

    assert source.name == "HUCE"
    assert source.normalized_url == "https://huce.edu.vn/news"
    assert source.schedule_cron == "0 2 * * *"
    assert source.next_run_at is not None
    assert source.next_run_at.tzinfo == UTC
    assert isinstance(source.next_run_at, datetime)


@pytest.mark.asyncio
async def test_source_service_rejects_disallowed_urls_and_invalid_cron() -> None:
    service = CrawlSourceService(
        FakeSourceRepository(),  # type: ignore[arg-type]
        normalizer=UrlNormalizer(allowed_domains=["huce.edu.vn"]),
    )
    with pytest.raises(BadRequestException):
        await service.create_source(
            CrawlSourceCreate(name="External", url="https://example.com/")
        )
    with pytest.raises(BadRequestException):
        await service.create_source(
            CrawlSourceCreate(name="Invalid schedule", url="https://huce.edu.vn/")
            .model_copy(update={"schedule_cron": "0 0 31 2 *"})
        )


@pytest.mark.asyncio
async def test_source_service_can_update_and_delete_a_managed_source() -> None:
    source = CrawlSource(
        id=uuid4(),
        name="HUCE",
        url="https://huce.edu.vn/",
        normalized_url="https://huce.edu.vn/",
        crawl_depth=2,
        schedule_cron="0 2 * * *",
        is_active=True,
        next_run_at=datetime(2026, 12, 6, tzinfo=UTC),
        claimed_until=datetime(2026, 12, 5, 12, 10, tzinfo=UTC),
        claim_token=uuid4(),
    )
    repository = FakeSourceRepository(source)
    service = CrawlSourceService(
        repository,  # type: ignore[arg-type]
        normalizer=UrlNormalizer(allowed_domains=["huce.edu.vn"]),
    )

    updated = await service.update_source(
        source.id,
        CrawlSourceUpdate(schedule_cron=None, is_active=False),
    )
    await service.delete_source(source.id)

    assert updated.schedule_cron is None
    assert updated.next_run_at is None
    assert updated.is_active is False
    assert updated.claimed_until is None
    assert updated.claim_token is None
    assert repository.deleted


@pytest.mark.asyncio
async def test_reactivating_paused_source_recomputes_past_next_run_at() -> None:
    past_run = datetime(2020, 1, 1, 2, 0, tzinfo=UTC)
    source = CrawlSource(
        id=uuid4(),
        name="HUCE",
        url="https://huce.edu.vn/",
        normalized_url="https://huce.edu.vn/",
        crawl_depth=1,
        schedule_cron="0 2 * * *",
        is_active=False,
        next_run_at=past_run,
    )
    repository = FakeSourceRepository(source)
    service = CrawlSourceService(
        repository,  # type: ignore[arg-type]
        normalizer=UrlNormalizer(allowed_domains=["huce.edu.vn"]),
    )

    before = datetime.now(UTC)
    updated = await service.update_source(
        source.id,
        CrawlSourceUpdate(is_active=True),
    )

    assert updated.is_active is True
    assert updated.next_run_at is not None
    assert updated.next_run_at > before
