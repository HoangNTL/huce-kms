from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CrawlSourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    url: str = Field(min_length=1, max_length=1000)
    crawl_depth: int = Field(default=1, ge=1, le=5)
    schedule_cron: str | None = Field(default=None, max_length=100)
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Source name cannot be empty.")
        return normalized

    @field_validator("url")
    @classmethod
    def normalize_url_whitespace(cls, value: str) -> str:
        return value.strip()

class CrawlSourceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    url: str | None = Field(default=None, min_length=1, max_length=1000)
    crawl_depth: int | None = Field(default=None, ge=1, le=5)
    schedule_cron: str | None = Field(default=None, max_length=100)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("Source name cannot be empty.")
        return normalized

    @field_validator("url")
    @classmethod
    def normalize_url_whitespace(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None

class CrawlSourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    url: str
    crawl_depth: int
    schedule_cron: str | None
    is_active: bool
    next_run_at: datetime | None
    last_crawled_at: datetime | None
    last_session_id: str | None
    last_error: str | None
    created_at: datetime
    updated_at: datetime


class CrawlerMetricsResponse(BaseModel):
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
    success_rate: float | None = Field(
        description="Successful URLs divided by attempted URLs, from 0.0 to 1.0; null when none were attempted."
    )
    average_duration_seconds: float | None
