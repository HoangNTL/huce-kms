from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class CrawlDirectRequest(BaseModel):
    url: str = Field(..., description="Target article or document URL to crawl")
    auto_ingest: bool = Field(default=False, description="Whether to automatically ingest to RAG after crawl")
    auto_publish: bool = Field(default=False, description="If auto-ingest is True, whether to index vectors immediately")
    category_id: UUID | None = Field(default=None, description="Optional category ID for ingested documents")


class DiscoverRequest(BaseModel):
    url: str = Field(..., description="Category listing page, sitemap or RSS feed URL")
    max_items: int = Field(default=50, ge=1, le=200, description="Maximum candidate links to discover")


class ApproveQueueRequest(BaseModel):
    queue_file: str | None = Field(default=None, description="Discovered queue file name (defaults to latest)")
    approved_urls: list[str] | None = Field(default=None, description="List of specific URLs to approve")
    approve_all: bool = Field(default=False, description="Approve all discovered URLs in the file")


class SelectedCrawlMedia(BaseModel):
    kind: Literal["document", "image"]
    file_name: str = Field(..., min_length=1, max_length=255)


class IngestSessionRequest(BaseModel):
    session_id: str | None = Field(default=None, description="Session ID to ingest")
    page_hash: str | None = Field(default=None, description="Specific page hash to ingest")
    category_id: UUID | None = Field(default=None, description="Category ID to assign")
    auto_publish: bool = Field(default=False, description="Index vectors into Qdrant immediately")
    selected_media: list[SelectedCrawlMedia] | None = Field(
        default=None,
        max_length=100,
        description="Specific downloaded page attachments to ingest; omitted means documents only.",
    )


class BackgroundIngestRequest(BaseModel):
    category_id: UUID | None = Field(default=None, description="Optional category ID to assign")
    auto_publish: bool = Field(default=False, description="Index vectors into Qdrant immediately")


class StartQueueRequest(BaseModel):
    auto_ingest: bool = Field(default=True, description="Whether to automatically ingest crawled pages into document repository")
    auto_publish: bool = Field(default=False, description="Whether to immediately vectorize and publish to RAG without review")
    category_id: UUID | None = Field(default=None, description="Optional category ID for ingested documents")
    max_concurrency: int = Field(default=2, ge=1, le=5, description="Concurrency level for crawling")
    clear_queue: bool = Field(default=True, description="Whether to clear the approved queue after completion")


class RemoveQueueItemRequest(BaseModel):
    url: str = Field(..., description="Target URL to remove from approved queue")


class StartQueueResponse(BaseModel):
    session_id: str = Field(..., description="Identifier of the started crawl session")
    status: str = Field(default="in_progress", description="Initial session status")
    total_urls: int = Field(..., description="Total URLs scheduled for crawling")
    message: str = Field(default="Phiên thu thập đã được khởi chạy ngầm thành công.", description="User-facing status message")


