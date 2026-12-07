from api.repositories.crawler_metrics import CrawlerMetricsRepository
from api.schemas.crawl_source import CrawlerMetricsResponse


class CrawlerMetricsService:
    """Build the public crawler metrics response from database aggregates."""

    def __init__(self, repository: CrawlerMetricsRepository) -> None:
        self.repository = repository

    async def get_metrics(self) -> CrawlerMetricsResponse:
        row = await self.repository.get_metrics()
        attempted = row.successful_urls + row.failed_urls
        success_rate = row.successful_urls / attempted if attempted else None
        return CrawlerMetricsResponse(
            total_sources=row.total_sources,
            active_sources=row.active_sources,
            scheduled_sources=row.scheduled_sources,
            total_sessions=row.total_sessions,
            in_progress_sessions=row.in_progress_sessions,
            completed_sessions=row.completed_sessions,
            failed_sessions=row.failed_sessions,
            total_urls=row.total_urls,
            successful_urls=row.successful_urls,
            failed_urls=row.failed_urls,
            success_rate=success_rate,
            average_duration_seconds=row.average_duration_seconds,
        )
