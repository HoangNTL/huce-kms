from dataclasses import dataclass

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.constants.enums import CrawlSessionStatus
from api.models.crawl_session import CrawlSession
from api.models.crawl_source import CrawlSource


@dataclass(frozen=True, slots=True)
class CrawlerMetricsRow:
    total_sources: int
    active_sources: int
    scheduled_sources: int
    total_sessions: int
    in_progress_sessions: int
    completed_sessions: int
    failed_sessions: int
    total_urls: int
    successful_urls: int
    failed_urls: int
    average_duration_seconds: float | None


class CrawlerMetricsRepository:
    """Read-only aggregate metrics for crawl sources, sessions, and URLs."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_metrics(self) -> CrawlerMetricsRow:
        source_query = select(
            func.count(CrawlSource.id).label("total_sources"),
            func.count(case((CrawlSource.is_active.is_(True), 1))).label("active_sources"),
            func.count(
                case(
                    (
                        CrawlSource.is_active.is_(True)
                        & CrawlSource.schedule_cron.is_not(None),
                        1,
                    )
                )
            ).label("scheduled_sources"),
        )
        source_row = (await self.session.execute(source_query)).one()

        session_query = select(
            func.count(CrawlSession.id).label("total_sessions"),
            func.count(
                case((CrawlSession.status == CrawlSessionStatus.IN_PROGRESS, 1))
            ).label("in_progress_sessions"),
            func.count(
                case((CrawlSession.status == CrawlSessionStatus.COMPLETED, 1))
            ).label("completed_sessions"),
            func.count(
                case(
                    (
                        CrawlSession.status.in_(
                            [
                                CrawlSessionStatus.FAILED,
                                CrawlSessionStatus.INTERRUPTED,
                            ]
                        ),
                        1,
                    )
                )
            ).label("failed_sessions"),
            func.coalesce(func.sum(CrawlSession.total_urls), 0).label("total_urls"),
            func.coalesce(func.sum(CrawlSession.successful), 0).label("successful_urls"),
            func.coalesce(func.sum(CrawlSession.failed), 0).label("failed_urls"),
            func.avg(
                case(
                    (
                        CrawlSession.status == CrawlSessionStatus.COMPLETED,
                        CrawlSession.duration_seconds,
                    )
                )
            ).label("average_duration_seconds"),
        )
        session_row = (await self.session.execute(session_query)).one()
        return CrawlerMetricsRow(
            total_sources=int(source_row.total_sources or 0),
            active_sources=int(source_row.active_sources or 0),
            scheduled_sources=int(source_row.scheduled_sources or 0),
            total_sessions=int(session_row.total_sessions or 0),
            in_progress_sessions=int(session_row.in_progress_sessions or 0),
            completed_sessions=int(session_row.completed_sessions or 0),
            failed_sessions=int(session_row.failed_sessions or 0),
            total_urls=int(session_row.total_urls or 0),
            successful_urls=int(session_row.successful_urls or 0),
            failed_urls=int(session_row.failed_urls or 0),
            average_duration_seconds=(
                float(session_row.average_duration_seconds)
                if session_row.average_duration_seconds is not None
                else None
            ),
        )
