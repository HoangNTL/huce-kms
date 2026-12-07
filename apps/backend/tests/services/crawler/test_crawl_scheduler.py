import asyncio
from unittest.mock import ANY, AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from api.core.exceptions import ConflictException
from api.services.crawler.scheduler import ClaimedSource, CrawlScheduler


@pytest.mark.asyncio
async def test_failed_dispatch_releases_only_its_claim_and_keeps_scheduler_alive() -> None:
    source = ClaimedSource(
        id=uuid4(),
        claim_token=uuid4(),
        name="HUCE",
        url="https://huce.edu.vn/",
        crawl_depth=1,
        schedule_cron="0 * * * *",
    )
    scheduler = CrawlScheduler(poll_seconds=1, lease_seconds=30)
    session_context = MagicMock()
    session_context.__aenter__ = AsyncMock(return_value=object())
    session_context.__aexit__ = AsyncMock(return_value=None)
    crawl_service = MagicMock()
    crawl_service.start_scheduled_crawl = AsyncMock(
        side_effect=RuntimeError("Discovery failed")
    )

    async def hold_lease(*args):
        await asyncio.Future()

    with (
        patch.object(scheduler, "_claim_source", AsyncMock(return_value=source)),
        patch.object(scheduler, "_release_claim", AsyncMock()) as release_claim,
        patch.object(scheduler, "_finish_claim", AsyncMock()) as finish_claim,
        patch.object(scheduler, "_renew_claim", side_effect=hold_lease),
        patch(
            "api.services.crawler.scheduler.async_session_factory",
            return_value=session_context,
        ),
        patch("api.services.crawler.scheduler.CrawlSessionRepository"),
        patch(
            "api.services.crawler.scheduler.CrawlerService",
            return_value=crawl_service,
        ),
    ):
        dispatched = await scheduler.dispatch_one_due_source()

    assert dispatched is True
    release_claim.assert_awaited_once_with(
        source.id,
        source.claim_token,
        now=ANY,
        error_message="Discovery failed",
    )
    finish_claim.assert_not_awaited()


@pytest.mark.asyncio
async def test_dispatch_skips_claiming_when_crawl_is_already_active() -> None:
    scheduler = CrawlScheduler(poll_seconds=1, lease_seconds=30)

    with (
        patch(
            "api.services.crawler.scheduler.crawl_task_manager.get_active_session_id",
            return_value="batch_active",
        ),
        patch.object(scheduler, "_claim_source", AsyncMock()) as claim_source,
    ):
        dispatched = await scheduler.dispatch_one_due_source()

    assert dispatched is False
    claim_source.assert_not_awaited()


@pytest.mark.asyncio
async def test_conflict_dispatch_backs_off_without_overwriting_last_error() -> None:
    source = ClaimedSource(
        id=uuid4(),
        claim_token=uuid4(),
        name="HUCE",
        url="https://huce.edu.vn/",
        crawl_depth=1,
        schedule_cron="0 * * * *",
    )
    scheduler = CrawlScheduler(poll_seconds=1, lease_seconds=30)
    session_context = MagicMock()
    session_context.__aenter__ = AsyncMock(return_value=object())
    session_context.__aexit__ = AsyncMock(return_value=None)
    crawl_service = MagicMock()
    crawl_service.start_scheduled_crawl = AsyncMock(
        side_effect=ConflictException(message="Crawl session 'batch_1' is already active.")
    )

    async def hold_lease(*args):
        await asyncio.Future()

    with (
        patch(
            "api.services.crawler.scheduler.crawl_task_manager.get_active_session_id",
            return_value=None,
        ),
        patch.object(scheduler, "_claim_source", AsyncMock(return_value=source)),
        patch.object(scheduler, "_release_claim", AsyncMock()) as release_claim,
        patch.object(scheduler, "_finish_claim", AsyncMock()) as finish_claim,
        patch.object(scheduler, "_renew_claim", side_effect=hold_lease),
        patch(
            "api.services.crawler.scheduler.async_session_factory",
            return_value=session_context,
        ),
        patch("api.services.crawler.scheduler.CrawlSessionRepository"),
        patch(
            "api.services.crawler.scheduler.CrawlerService",
            return_value=crawl_service,
        ),
    ):
        dispatched = await scheduler.dispatch_one_due_source()

    assert dispatched is False
    release_claim.assert_awaited_once_with(
        source.id,
        source.claim_token,
        now=ANY,
        error_message=None,
    )
    finish_claim.assert_not_awaited()
