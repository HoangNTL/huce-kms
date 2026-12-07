from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class ServiceHealthStatus(StrEnum):
    """3-state health status for platform infrastructure and AI providers."""

    HEALTHY = "healthy"
    DEGRADED = "degraded"
    DOWN = "down"


class ServiceStatus(BaseModel):
    """Health snapshot for a single infrastructure service or AI provider."""

    name: str = Field(description="Human-readable service or provider name")
    status: ServiceHealthStatus = Field(description="3-state health status: healthy, degraded, or down")
    latency_ms: float | None = Field(default=None, description="Probe round-trip latency in milliseconds")
    details: str | None = Field(default=None, description="Safe user-facing status summary (never raw exception text)")
    error_code: str | None = Field(default=None, description="Machine-readable error code when degraded or down")
    cooldown_until: datetime | None = Field(
        default=None,
        description="UTC timestamp until which an AI provider is in circuit-breaker cooldown",
    )


class DocumentStatusBreakdown(BaseModel):
    """Non-deleted document counts grouped by DocumentStatus FSM state."""

    uploaded: int = Field(default=0, description="Documents in UPLOADED (0) state")
    pending: int = Field(default=0, description="Documents in PENDING (1) state")
    processing: int = Field(default=0, description="Documents in PROCESSING (2) state")
    indexed: int = Field(default=0, description="Documents in INDEXED (3) state")
    failed: int = Field(default=0, description="Documents in FAILED (4) state")


class CategoryDocumentCount(BaseModel):
    """Document distribution entry grouped by category (active non-deleted documents only)."""

    category_id: str | None = Field(default=None, description="Category UUID or null for uncategorized")
    category_name: str = Field(description="Category display name")
    count: int = Field(default=0, description="Number of active documents in this category")


class ChatStats(BaseModel):
    """Chat usage metrics. Question counts include only messages with role='user'."""

    total_conversations: int = Field(default=0, description="Total chat conversations in PostgreSQL")
    questions_today: int = Field(
        default=0,
        description="User questions (role='user') created today in Asia/Ho_Chi_Minh timezone",
    )
    questions_last_7_days: int = Field(
        default=0,
        description="User questions (role='user') created in the last 7 days (inclusive of today) in Asia/Ho_Chi_Minh",
    )


class FeedbackStats(BaseModel):
    """Assistant answer quality metrics computed over assistant messages with feedback IN ('like', 'dislike')."""

    likes: int = Field(default=0, description="Count of assistant messages rated 'like'")
    dislikes: int = Field(default=0, description="Count of assistant messages rated 'dislike'")
    sample_size: int = Field(default=0, description="Total rated assistant messages (likes + dislikes)")
    satisfaction_rate: float | None = Field(
        default=None,
        description="likes / (likes + dislikes) rounded to 4 decimals; null when sample_size == 0",
    )


class CrawlerStats(BaseModel):
    """Summary of batch crawl sessions and database-backed review queue."""

    recent_sessions_7d: int = Field(
        default=0,
        description="Crawl sessions started in the last 7 days in Asia/Ho_Chi_Minh timezone",
    )
    in_progress_sessions: int = Field(default=0, description="Sessions with status IN_PROGRESS (1)")
    failed_sessions: int = Field(default=0, description="Sessions with status FAILED (3)")
    interrupted_sessions: int = Field(default=0, description="Sessions with status INTERRUPTED (5)")
    review_queue_pending: int | None = Field(
        default=None,
        description="Count of discovered URLs awaiting admin review in PostgreSQL; null if unavailable",
    )


class DailyQuestionCount(BaseModel):
    """Single day bucket in the 7-day user question time series (role='user' only)."""

    date: str = Field(description="Calendar date YYYY-MM-DD in Asia/Ho_Chi_Minh timezone")
    count: int = Field(default=0, description="Number of user questions (role='user') on this day")


class DashboardStatsResponse(BaseModel):
    """Overall platform statistics and service health snapshot (additive, backward-compatible)."""

    # Existing backward-compatible fields
    total_documents: int = Field(default=0, description="Total active (non-deleted) documents in knowledge base")
    total_chunks: int = Field(default=0, description="Total vector chunks indexed")
    total_users: int = Field(default=0, description="Total registered accounts")
    active_users: int = Field(default=0, description="Total active accounts")
    total_categories: int = Field(default=0, description="Total document categories")
    total_file_size_bytes: int = Field(default=0, description="Total storage bytes of active (non-deleted) documents")
    indexed_documents: int = Field(default=0, description="Total active documents successfully indexed")
    services: list[ServiceStatus] = Field(default_factory=list, description="Platform infrastructure & AI health")

    # Additive fields introduced in PR2 (nullable on partial failure; check `errors`)
    document_status_breakdown: DocumentStatusBreakdown | None = Field(
        default=None,
        description="Active document counts broken down by ingestion status (null if documents query failed)",
    )
    documents_by_category: list[CategoryDocumentCount] | None = Field(
        default=None,
        description="Active document distribution grouped by category (null if documents query failed)",
    )
    chat: ChatStats | None = Field(
        default=None,
        description="Chat conversation and user question counts (role='user' only; null if chat query failed)",
    )
    feedback: FeedbackStats | None = Field(
        default=None,
        description="Assistant feedback counts and satisfaction rate (assistant messages only; null if chat query failed)",
    )
    crawler: CrawlerStats | None = Field(
        default=None,
        description="Crawl session counts and database-backed review queue pending count (null if crawler query failed)",
    )
    questions_per_day_7d: list[DailyQuestionCount] | None = Field(
        default=None,
        description="Zero-filled 7-day time series of user questions (role='user') in Asia/Ho_Chi_Minh (null if chat query failed)",
    )
    errors: list[str] = Field(
        default_factory=list,
        description="Generic identifiers of stats sections that failed to load (e.g. 'documents', 'catalog', 'chat', 'crawler'); never contains raw exception text",
    )
