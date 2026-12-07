from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import case, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from api.constants.enums import CrawlSessionStatus, DocumentStatus, ReviewQueueStatus
from api.models.category import Category
from api.models.chat import ChatConversation, ChatMessage
from api.models.crawl_queue_item import CrawlQueueItem
from api.models.crawl_session import CrawlSession
from api.models.document import Document
from api.models.document_chunk import DocumentChunk
from api.models.user import User


@dataclass(frozen=True, slots=True)
class DocumentAggregateRow:
    total_documents: int
    total_file_size_bytes: int
    uploaded: int
    pending: int
    processing: int
    indexed: int
    failed: int


@dataclass(frozen=True, slots=True)
class UserAndCatalogAggregateRow:
    total_users: int
    active_users: int
    total_categories: int
    total_chunks: int
    total_conversations: int


@dataclass(frozen=True, slots=True)
class ChatAndFeedbackAggregateRow:
    questions_today: int
    questions_last_7_days: int
    likes: int
    dislikes: int


@dataclass(frozen=True, slots=True)
class CrawlerSessionAggregateRow:
    recent_sessions_7d: int
    in_progress_sessions: int
    failed_sessions: int
    interrupted_sessions: int


class DashboardRepository:
    """Read-only aggregated queries for the Admin Dashboard."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def ping(self) -> None:
        """Execute a lightweight database connectivity check."""
        await self.session.execute(select(1))

    async def get_document_aggregates(self) -> DocumentAggregateRow:
        """Aggregate active (non-deleted) document totals, storage bytes, and status breakdown in 1 query."""
        stmt = select(
            func.count(Document.id).label("total_documents"),
            func.coalesce(func.sum(Document.file_size), 0).label("total_file_size_bytes"),
            func.count(case((Document.status == DocumentStatus.UPLOADED, 1))).label("uploaded"),
            func.count(case((Document.status == DocumentStatus.PENDING, 1))).label("pending"),
            func.count(case((Document.status == DocumentStatus.PROCESSING, 1))).label("processing"),
            func.count(case((Document.status == DocumentStatus.INDEXED, 1))).label("indexed"),
            func.count(case((Document.status == DocumentStatus.FAILED, 1))).label("failed"),
        ).where(Document.deleted_at.is_(None))
        row = (await self.session.execute(stmt)).one()
        return DocumentAggregateRow(
            total_documents=int(row.total_documents or 0),
            total_file_size_bytes=int(row.total_file_size_bytes or 0),
            uploaded=int(row.uploaded or 0),
            pending=int(row.pending or 0),
            processing=int(row.processing or 0),
            indexed=int(row.indexed or 0),
            failed=int(row.failed or 0),
        )

    async def get_documents_by_category(self) -> list[tuple[str | None, str, int]]:
        """Group active (non-deleted) documents by category."""
        stmt = (
            select(
                Document.category_id,
                func.coalesce(Category.name, "Chưa phân loại").label("category_name"),
                func.count(Document.id).label("doc_count"),
            )
            .outerjoin(Category, Document.category_id == Category.id)
            .where(Document.deleted_at.is_(None))
            .group_by(Document.category_id, Category.name)
            .order_by(func.count(Document.id).desc())
        )
        rows = (await self.session.execute(stmt)).all()
        return [
            (str(r.category_id) if r.category_id is not None else None, str(r.category_name), int(r.doc_count or 0))
            for r in rows
        ]

    async def get_user_and_catalog_counts(self) -> UserAndCatalogAggregateRow:
        """Fetch user, category, chunk, and conversation counts in a single scalar-subquery round-trip."""
        stmt = select(
            select(func.count(User.id)).scalar_subquery().label("total_users"),
            select(func.count(User.id)).where(User.is_active.is_(True)).scalar_subquery().label("active_users"),
            select(func.count(Category.id)).scalar_subquery().label("total_categories"),
            select(func.count(DocumentChunk.id)).scalar_subquery().label("total_chunks"),
            select(func.count(ChatConversation.id)).scalar_subquery().label("total_conversations"),
        )
        row = (await self.session.execute(stmt)).one()
        return UserAndCatalogAggregateRow(
            total_users=int(row.total_users or 0),
            active_users=int(row.active_users or 0),
            total_categories=int(row.total_categories or 0),
            total_chunks=int(row.total_chunks or 0),
            total_conversations=int(row.total_conversations or 0),
        )

    async def get_chat_and_feedback_aggregates(
        self,
        *,
        today_start_utc: datetime,
        week_start_utc: datetime,
        end_utc: datetime,
    ) -> ChatAndFeedbackAggregateRow:
        """Aggregate today/7d user questions and assistant feedback counts in 1 query."""
        stmt = select(
            func.count(
                case(
                    (
                        (ChatMessage.role == "user")
                        & (ChatMessage.created_at >= today_start_utc)
                        & (ChatMessage.created_at < end_utc),
                        1,
                    )
                )
            ).label("questions_today"),
            func.count(
                case(
                    (
                        (ChatMessage.role == "user")
                        & (ChatMessage.created_at >= week_start_utc)
                        & (ChatMessage.created_at < end_utc),
                        1,
                    )
                )
            ).label("questions_last_7_days"),
            func.count(
                case(((ChatMessage.role == "assistant") & (ChatMessage.feedback == "like"), 1))
            ).label("likes"),
            func.count(
                case(((ChatMessage.role == "assistant") & (ChatMessage.feedback == "dislike"), 1))
            ).label("dislikes"),
        )
        row = (await self.session.execute(stmt)).one()
        return ChatAndFeedbackAggregateRow(
            questions_today=int(row.questions_today or 0),
            questions_last_7_days=int(row.questions_last_7_days or 0),
            likes=int(row.likes or 0),
            dislikes=int(row.dislikes or 0),
        )

    async def get_daily_question_series(
        self,
        *,
        start_date_local: date,
        end_date_local: date,
        week_start_utc: datetime,
        end_utc: datetime,
        timezone_name: str = "Asia/Ho_Chi_Minh",
    ) -> list[tuple[date, int]]:
        """Return zero-filled daily user question counts using PostgreSQL generate_series.

        Range predicates use UTC [week_start_utc, end_utc) so an index on (role, created_at)
        remains usable; timezone conversion is applied only in the SELECT/GROUP BY bucket.
        """
        stmt = text(
            """
            WITH days AS (
                SELECT generate_series(
                    CAST(:start_date_local AS date),
                    CAST(:end_date_local AS date),
                    INTERVAL '1 day'
                )::date AS day
            ),
            daily_counts AS (
                SELECT
                    DATE(created_at AT TIME ZONE :tz_name) AS day,
                    COUNT(*)::int AS cnt
                FROM chat_messages
                WHERE role = 'user'
                  AND created_at >= :week_start_utc
                  AND created_at < :end_utc
                GROUP BY 1
            )
            SELECT days.day, COALESCE(daily_counts.cnt, 0) AS cnt
            FROM days
            LEFT JOIN daily_counts ON daily_counts.day = days.day
            ORDER BY days.day ASC
            """
        )
        rows = (
            await self.session.execute(
                stmt,
                {
                    "start_date_local": start_date_local,
                    "end_date_local": end_date_local,
                    "week_start_utc": week_start_utc,
                    "end_utc": end_utc,
                    "tz_name": timezone_name,
                },
            )
        ).all()
        return [(r[0], int(r[1] or 0)) for r in rows]

    async def get_crawler_session_aggregates(
        self,
        *,
        week_start_utc: datetime,
    ) -> CrawlerSessionAggregateRow:
        """Aggregate crawl session counts in 1 query using CrawlSessionStatus enum values."""
        stmt = select(
            func.count(case((CrawlSession.started_at >= week_start_utc, 1))).label("recent_sessions_7d"),
            func.count(case((CrawlSession.status == CrawlSessionStatus.IN_PROGRESS, 1))).label("in_progress_sessions"),
            func.count(case((CrawlSession.status == CrawlSessionStatus.FAILED, 1))).label("failed_sessions"),
            func.count(case((CrawlSession.status == CrawlSessionStatus.INTERRUPTED, 1))).label("interrupted_sessions"),
        )
        row = (await self.session.execute(stmt)).one()
        return CrawlerSessionAggregateRow(
            recent_sessions_7d=int(row.recent_sessions_7d or 0),
            in_progress_sessions=int(row.in_progress_sessions or 0),
            failed_sessions=int(row.failed_sessions or 0),
            interrupted_sessions=int(row.interrupted_sessions or 0),
        )

    async def get_review_queue_pending_count(self) -> int:
        """Count discovered crawl URLs waiting for admin review."""
        stmt = select(func.count(CrawlQueueItem.id)).where(
            CrawlQueueItem.status == ReviewQueueStatus.PENDING
        )
        result = await self.session.execute(stmt)
        return int(result.scalar_one() or 0)
