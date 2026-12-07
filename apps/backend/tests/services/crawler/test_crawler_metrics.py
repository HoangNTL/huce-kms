from unittest.mock import AsyncMock, MagicMock

import pytest

from api.repositories.crawler_metrics import CrawlerMetricsRow
from api.services.crawler.metrics import CrawlerMetricsService


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("successful", "failed", "expected_rate"),
    [(3, 1, 0.75), (0, 0, None)],
)
async def test_crawler_metrics_success_rate(
    successful: int,
    failed: int,
    expected_rate: float | None,
) -> None:
    repository = MagicMock()
    repository.get_metrics = AsyncMock(
        return_value=CrawlerMetricsRow(
            total_sources=4,
            active_sources=3,
            scheduled_sources=2,
            total_sessions=5,
            in_progress_sessions=1,
            completed_sessions=3,
            failed_sessions=1,
            total_urls=successful + failed,
            successful_urls=successful,
            failed_urls=failed,
            average_duration_seconds=12.5,
        )
    )

    metrics = await CrawlerMetricsService(repository).get_metrics()

    assert metrics.success_rate == expected_rate
    assert metrics.total_sources == 4
    assert metrics.total_urls == successful + failed
