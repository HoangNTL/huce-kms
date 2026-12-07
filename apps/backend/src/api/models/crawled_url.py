from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Index, SmallInteger, String, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from api.core.database import Base, TimestampMixin, uuid7


class CrawledUrl(Base, TimestampMixin):
    """HTTP validators and crawl state for a canonical source URL."""

    __tablename__ = "crawled_urls"

    id: Mapped[UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid7,
        server_default=text("gen_random_uuid()"),
    )
    normalized_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    url_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    final_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    etag: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    last_modified: Mapped[str | None] = mapped_column(String(100), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(80), nullable=False)
    page_hash: Mapped[str] = mapped_column(String(16), nullable=False)
    last_status_code: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    last_crawled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    last_checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    __table_args__ = (
        Index("uq_crawled_urls_url_hash", "url_hash", unique=True),
        Index("ix_crawled_urls_last_checked_at", "last_checked_at"),
    )
