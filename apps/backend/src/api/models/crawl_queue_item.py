from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Index, SmallInteger, String, Text, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from api.constants.enums import ReviewQueueStatus
from api.core.database import Base, TimestampMixin, uuid7


class CrawlQueueItem(Base, TimestampMixin):
    """A discovered URL and its review/crawl lifecycle state."""

    __tablename__ = "crawl_queue_items"

    id: Mapped[UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid7,
        server_default=text("gen_random_uuid()"),
    )
    batch_key: Mapped[str] = mapped_column(String(100), nullable=False)
    source_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    url: Mapped[str] = mapped_column(String(1000), nullable=False)
    normalized_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    url_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    published_at: Mapped[str | None] = mapped_column(String(100), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    thumbnail_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    status: Mapped[int] = mapped_column(
        SmallInteger,
        default=ReviewQueueStatus.PENDING,
        server_default=text("0"),
        nullable=False,
        index=True,
    )
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("uq_crawl_queue_items_url_hash", "url_hash", unique=True),
        Index("ix_crawl_queue_items_batch_status", "batch_key", "status"),
        Index("ix_crawl_queue_items_discovered_at", "discovered_at"),
    )

    def __repr__(self) -> str:
        return f"<CrawlQueueItem {self.url} status={self.status}>"
