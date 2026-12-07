from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import FileResponse

from api.core.audit import write_audit_log
from api.core.dependencies import AdminUserDep, DatabaseDep, OptionalCurrentUserDep
from api.core.exceptions import ForbiddenException, UnauthorizedException
from api.core.providers import get_embedding_manager, get_vector_store
from api.repositories.category import CategoryRepository
from api.repositories.crawl_queue_item import CrawlQueueItemRepository
from api.repositories.crawl_session import CrawlSessionRepository
from api.repositories.crawl_source import CrawlSourceRepository
from api.repositories.crawled_url import CrawledUrlRepository
from api.repositories.crawler_metrics import CrawlerMetricsRepository
from api.repositories.document import DocumentRepository
from api.repositories.document_chunk import DocumentChunkRepository
from api.schemas.common import BaseResponse
from api.schemas.crawl_source import (
    CrawlerMetricsResponse,
    CrawlSourceCreate,
    CrawlSourceResponse,
    CrawlSourceUpdate,
)
from api.schemas.crawler import (
    ApproveQueueRequest,
    BackgroundIngestRequest,
    CrawlDirectRequest,
    DiscoverRequest,
    IngestSessionRequest,
    StartQueueRequest,
)
from api.services.ai.managers.embedding_manager import EmbeddingManager
from api.services.crawler.ingestion.adapter import CrawlIngestionAdapter
from api.services.crawler.metrics import CrawlerMetricsService
from api.services.crawler.service import CrawlerService
from api.services.crawler.source_service import CrawlSourceService
from api.services.document import DocumentService
from api.services.rag.vector_store import QdrantVectorStore

router = APIRouter()


def get_crawler_service(
    db: DatabaseDep,
    embedder: Annotated[EmbeddingManager, Depends(get_embedding_manager)],
    vector_store: Annotated[QdrantVectorStore, Depends(get_vector_store)],
) -> CrawlerService:
    doc_repo = DocumentRepository(db)
    chunk_repo = DocumentChunkRepository(db)
    cat_repo = CategoryRepository(db)
    doc_service = DocumentService(
        document_repo=doc_repo,
        chunk_repo=chunk_repo,
        category_repo=cat_repo,
        embedder=embedder,
        vector_store=vector_store,
    )
    adapter = CrawlIngestionAdapter(
        document_service=doc_service,
        document_repo=doc_repo,
        category_repo=cat_repo,
    )
    return CrawlerService(
        session_repo=CrawlSessionRepository(db),
        queue_repo=CrawlQueueItemRepository(db),
        crawled_url_repo=CrawledUrlRepository(db),
        adapter=adapter,
    )


CrawlerServiceDep = Annotated[CrawlerService, Depends(get_crawler_service)]


def get_crawl_source_service(db: DatabaseDep) -> CrawlSourceService:
    return CrawlSourceService(CrawlSourceRepository(db))


CrawlSourceServiceDep = Annotated[CrawlSourceService, Depends(get_crawl_source_service)]


def get_crawler_metrics_service(db: DatabaseDep) -> CrawlerMetricsService:
    return CrawlerMetricsService(CrawlerMetricsRepository(db))


CrawlerMetricsServiceDep = Annotated[
    CrawlerMetricsService,
    Depends(get_crawler_metrics_service),
]


@router.get(
    "/sources",
    response_model=BaseResponse[list[CrawlSourceResponse]],
    summary="List managed crawl sources (Admin only)",
)
async def list_crawl_sources(
    admin: AdminUserDep,
    service: CrawlSourceServiceDep,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=200),
) -> BaseResponse[list[CrawlSourceResponse]]:
    sources = await service.list_sources(skip=skip, limit=limit)
    return BaseResponse(
        code="CRAWL_SOURCES_LISTED",
        message=f"Retrieved {len(sources)} managed crawl sources.",
        data=[CrawlSourceResponse.model_validate(source) for source in sources],
    )


@router.post(
    "/sources",
    response_model=BaseResponse[CrawlSourceResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create a managed crawl source (Admin only)",
)
async def create_crawl_source(
    request: Request,
    payload: CrawlSourceCreate,
    admin: AdminUserDep,
    db: DatabaseDep,
    service: CrawlSourceServiceDep,
) -> BaseResponse[CrawlSourceResponse]:
    source = await service.create_source(payload)
    await write_audit_log(
        db,
        action="crawler.source.create",
        user_id=admin.id,
        target_type="crawl_source",
        target_id=str(source.id),
        extra={
            "url": source.url,
            "crawl_depth": source.crawl_depth,
            "schedule_cron": source.schedule_cron,
        },
        request=request,
    )
    return BaseResponse(
        code="CRAWL_SOURCE_CREATED",
        message="Managed crawl source created.",
        data=CrawlSourceResponse.model_validate(source),
    )


@router.patch(
    "/sources/{source_id}",
    response_model=BaseResponse[CrawlSourceResponse],
    summary="Update a managed crawl source (Admin only)",
)
async def update_crawl_source(
    request: Request,
    source_id: UUID,
    payload: CrawlSourceUpdate,
    admin: AdminUserDep,
    db: DatabaseDep,
    service: CrawlSourceServiceDep,
) -> BaseResponse[CrawlSourceResponse]:
    source = await service.update_source(source_id, payload)
    await write_audit_log(
        db,
        action="crawler.source.update",
        user_id=admin.id,
        target_type="crawl_source",
        target_id=str(source.id),
        extra={"fields": sorted(payload.model_dump(exclude_unset=True).keys())},
        request=request,
    )
    return BaseResponse(
        code="CRAWL_SOURCE_UPDATED",
        message="Managed crawl source updated.",
        data=CrawlSourceResponse.model_validate(source),
    )


@router.delete(
    "/sources/{source_id}",
    response_model=BaseResponse[dict[str, str]],
    summary="Delete a managed crawl source (Admin only)",
)
async def delete_crawl_source(
    request: Request,
    source_id: UUID,
    admin: AdminUserDep,
    db: DatabaseDep,
    service: CrawlSourceServiceDep,
) -> BaseResponse[dict[str, str]]:
    await service.delete_source(source_id)
    await write_audit_log(
        db,
        action="crawler.source.delete",
        user_id=admin.id,
        target_type="crawl_source",
        target_id=str(source_id),
        request=request,
    )
    return BaseResponse(
        code="CRAWL_SOURCE_DELETED",
        message="Managed crawl source deleted.",
        data={"id": str(source_id)},
    )


@router.get(
    "/metrics",
    response_model=BaseResponse[CrawlerMetricsResponse],
    summary="Get aggregate crawler metrics (Admin only)",
)
async def get_crawler_metrics(
    admin: AdminUserDep,
    service: CrawlerMetricsServiceDep,
) -> BaseResponse[CrawlerMetricsResponse]:
    return BaseResponse(
        code="CRAWLER_METRICS_FETCHED",
        message="Crawler metrics fetched successfully.",
        data=await service.get_metrics(),
    )


@router.post(
    "/crawl",
    response_model=BaseResponse[dict[str, Any]],
    status_code=status.HTTP_200_OK,
    summary="Crawl a specific URL, extract content & media, optionally ingest to RAG (Admin only)",
)
async def crawl_direct_url(
    payload: CrawlDirectRequest,
    admin: AdminUserDep,
    service: CrawlerServiceDep,
) -> BaseResponse[dict[str, Any]]:
    data = await service.crawl_direct_url(payload=payload, created_by_id=admin.id)
    return BaseResponse(
        code="CRAWL_SUCCESS",
        message=f"Successfully crawled URL: {payload.url}",
        data=data,
    )


@router.post(
    "/discover",
    response_model=BaseResponse[dict[str, Any]],
    status_code=status.HTTP_200_OK,
    summary="Discover candidate article URLs from category listing, sitemap or RSS (Admin only)",
)
async def discover_urls(
    payload: DiscoverRequest,
    admin: AdminUserDep,
    service: CrawlerServiceDep,
) -> BaseResponse[dict[str, Any]]:
    data = await service.discover_urls(payload=payload)
    return BaseResponse(
        code="DISCOVERY_SUCCESS",
        message=f"Discovered {data['total_discovered']} candidate URLs.",
        data=data,
    )


@router.get(
    "/queue",
    response_model=BaseResponse[dict[str, Any]],
    status_code=status.HTTP_200_OK,
    summary="Get discovered queue files and approved URLs (Admin only)",
)
async def get_crawl_queue(
    admin: AdminUserDep,
    service: CrawlerServiceDep,
) -> BaseResponse[dict[str, Any]]:
    return BaseResponse(
        code="QUEUE_FETCHED",
        message="Review queue fetched successfully.",
        data=await service.get_queue(),
    )


@router.post(
    "/queue/approve",
    response_model=BaseResponse[dict[str, Any]],
    status_code=status.HTTP_200_OK,
    summary="Approve discovered URLs into the approved execution queue (Admin only)",
)
async def approve_queue_urls(
    request: Request,
    payload: ApproveQueueRequest,
    admin: AdminUserDep,
    db: DatabaseDep,
    service: CrawlerServiceDep,
) -> BaseResponse[dict[str, Any]]:
    data = await service.approve_queue_urls(payload=payload)
    await write_audit_log(
        db,
        action="crawler.approve",
        user_id=admin.id,
        target_type="crawl_queue",
        extra={"total_approved": data.get("total_approved")},
        request=request,
    )
    return BaseResponse(
        code="QUEUE_APPROVED",
        message=f"Approved {data['total_approved']} URLs for crawling.",
        data=data,
    )


@router.post(
    "/queue/start",
    response_model=BaseResponse[dict[str, Any]],
    status_code=status.HTTP_202_ACCEPTED,
    summary="Start crawling all approved URLs asynchronously in background (Admin only)",
)
async def start_crawling_queue(
    request: Request,
    payload: StartQueueRequest,
    admin: AdminUserDep,
    db: DatabaseDep,
    service: CrawlerServiceDep,
) -> BaseResponse[dict[str, Any]]:
    response_dto = await service.start_crawling_queue(payload=payload, created_by_id=admin.id)
    await write_audit_log(
        db,
        action="crawler.start",
        user_id=admin.id,
        target_type="crawl_session",
        target_id=response_dto.session_id,
        extra={"total_urls": response_dto.total_urls, "auto_ingest": payload.auto_ingest},
        request=request,
    )
    return BaseResponse(
        code="QUEUE_CRAWL_STARTED",
        message=f"Đã bắt đầu phiên thu thập ngầm cho {response_dto.total_urls} liên kết.",
        data=response_dto.model_dump(),
    )


@router.delete(
    "/queue",
    response_model=BaseResponse[dict[str, Any]],
    status_code=status.HTTP_200_OK,
    summary="Clear all URLs from approved queue (Admin only)",
)
async def clear_crawl_queue(
    admin: AdminUserDep,
    service: CrawlerServiceDep,
) -> BaseResponse[dict[str, Any]]:
    return BaseResponse(
        code="QUEUE_CLEARED",
        message="Đã xóa toàn bộ liên kết trong hàng đợi duyệt.",
        data=await service.clear_queue(),
    )


@router.delete(
    "/queue/item",
    response_model=BaseResponse[dict[str, Any]],
    status_code=status.HTTP_200_OK,
    summary="Remove a specific URL from approved queue (Admin only)",
)
async def remove_queue_item(
    url: str,
    admin: AdminUserDep,
    service: CrawlerServiceDep,
) -> BaseResponse[dict[str, Any]]:
    return BaseResponse(
        code="QUEUE_ITEM_REMOVED",
        message="Đã xóa liên kết khỏi hàng đợi duyệt.",
        data=await service.remove_queue_item(url),
    )


@router.post(
    "/ingest",
    response_model=BaseResponse[dict[str, Any]],
    status_code=status.HTTP_200_OK,
    summary="Ingest a crawled session or page into Document/RAG system (Admin only)",
)
async def ingest_crawl_artifacts(
    payload: IngestSessionRequest,
    admin: AdminUserDep,
    service: CrawlerServiceDep,
) -> BaseResponse[dict[str, Any]]:
    message, data = await service.ingest_artifacts(payload=payload, created_by_id=admin.id)
    return BaseResponse(
        code="INGEST_SUCCESS",
        message=message,
        data=data,
    )


@router.post(
    "/sessions/{session_id}/cancel",
    response_model=BaseResponse[dict[str, Any]],
    status_code=status.HTTP_200_OK,
    summary="Cancel an active crawl session (Admin only)",
)
async def cancel_crawl_session(
    request: Request,
    session_id: str,
    admin: AdminUserDep,
    db: DatabaseDep,
    service: CrawlerServiceDep,
) -> BaseResponse[dict[str, Any]]:
    code, message, data = await service.cancel_session(session_id)
    await write_audit_log(
        db,
        action="crawler.stop",
        user_id=admin.id,
        target_type="crawl_session",
        target_id=session_id,
        extra={"result_code": code},
        request=request,
    )
    return BaseResponse(code=code, message=message, data=data)


@router.post(
    "/sessions/{session_id}/resume",
    response_model=BaseResponse[dict[str, Any]],
    status_code=status.HTTP_202_ACCEPTED,
    summary="Resume unfinished URLs from a terminal crawl session (Admin only)",
)
async def resume_crawl_session(
    request: Request,
    session_id: str,
    admin: AdminUserDep,
    db: DatabaseDep,
    service: CrawlerServiceDep,
) -> BaseResponse[dict[str, Any]]:
    response_dto = await service.resume_crawling_session(
        session_id=session_id,
        created_by_id=admin.id,
    )
    await write_audit_log(
        db,
        action="crawler.resume",
        user_id=admin.id,
        target_type="crawl_session",
        target_id=response_dto.session_id,
        extra={"resumed_from": session_id, "total_urls": response_dto.total_urls},
        request=request,
    )
    return BaseResponse(
        code="QUEUE_CRAWL_RESUMED",
        message=response_dto.message,
        data=response_dto.model_dump(),
    )


@router.post(
    "/sessions/{session_id}/ingest",
    response_model=BaseResponse[dict[str, Any]],
    status_code=status.HTTP_202_ACCEPTED,
    summary="Start background ingestion of a completed crawl session (Admin only)",
)
async def ingest_crawl_session_background(
    request: Request,
    session_id: str,
    payload: BackgroundIngestRequest,
    admin: AdminUserDep,
    db: DatabaseDep,
    service: CrawlerServiceDep,
) -> BaseResponse[dict[str, Any]]:
    data = await service.start_background_session_ingestion(
        session_id=session_id,
        category_id=payload.category_id,
        auto_publish=payload.auto_publish,
        created_by_id=admin.id,
    )
    await write_audit_log(
        db,
        action="crawler.ingest.start",
        user_id=admin.id,
        target_type="crawl_session",
        target_id=session_id,
        extra={"auto_publish": payload.auto_publish},
        request=request,
    )
    return BaseResponse(
        code="INGEST_STARTED",
        message="Đã đưa tác vụ lưu kho vào hàng đợi nền.",
        data=data,
    )


@router.get(
    "/sessions",
    response_model=BaseResponse[list[dict[str, Any]]],
    status_code=status.HTTP_200_OK,
    summary="List past crawl sessions (Admin only)",
)
async def list_crawl_sessions(
    admin: AdminUserDep,
    service: CrawlerServiceDep,
) -> BaseResponse[list[dict[str, Any]]]:
    results = await service.list_sessions()
    return BaseResponse(
        code="SESSIONS_LISTED",
        message=f"Retrieved {len(results)} crawl sessions.",
        data=results,
    )


@router.get(
    "/sessions/{session_id}",
    response_model=BaseResponse[dict[str, Any]],
    status_code=status.HTTP_200_OK,
    summary="Get detailed crawl session results and artifacts for inspection (Admin only)",
)
async def get_crawl_session_details(
    session_id: str,
    admin: AdminUserDep,
    service: CrawlerServiceDep,
) -> BaseResponse[dict[str, Any]]:
    safe_session_id, data = await service.get_session_details(session_id)
    return BaseResponse(
        code="SESSION_DETAILS_FETCHED",
        message=f"Chi tiết phiên thu thập {safe_session_id}",
        data=data,
    )


@router.get(
    "/media/{page_hash}/{media_type}/{filename}",
    summary="Download or preview an artifact file (PDF, image) from a crawled page (Admin or valid signed URL)",
)
async def get_crawl_media_file(
    page_hash: str,
    media_type: str,
    filename: str,
    current_user: OptionalCurrentUserDep,
    exp: int | None = Query(default=None, description="Unix expiry timestamp for signed media URL"),
    sig: str | None = Query(default=None, description="HMAC-SHA256 signature for signed media URL"),
):
    is_admin = current_user is not None and current_user.is_admin
    has_valid_sig = CrawlerService.verify_media_signature(
        page_hash=page_hash,
        media_type=media_type,
        filename=filename,
        exp=exp,
        sig=sig,
    )
    if not is_admin and not has_valid_sig:
        if current_user is not None:
            raise ForbiddenException(message="Admin access required to view crawled media.")
        if exp is not None or sig is not None:
            raise ForbiddenException(message="Invalid or expired media signature.")
        raise UnauthorizedException(message="Authentication required to view crawled media.")

    file_path, mime_type, safe_name = CrawlerService().resolve_media_file(
        page_hash=page_hash,
        media_type=media_type,
        filename=filename,
    )
    return FileResponse(
        path=str(file_path),
        media_type=mime_type,
        filename=safe_name,
        content_disposition_type="inline",
    )
