from typing import Annotated, Any
from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import FileResponse

from api.core.audit import write_audit_log
from api.core.dependencies import AdminUserDep, DatabaseDep
from api.repositories.category import CategoryRepository
from api.repositories.crawl_session import CrawlSessionRepository
from api.repositories.document import DocumentRepository
from api.repositories.document_chunk import DocumentChunkRepository
from api.schemas.common import BaseResponse
from api.schemas.crawler import (
    ApproveQueueRequest,
    CrawlDirectRequest,
    DiscoverRequest,
    IngestSessionRequest,
    StartQueueRequest,
)
from api.services.ai.managers.embedding_manager import EmbeddingManager
from api.services.crawler.ingestion.adapter import CrawlIngestionAdapter
from api.services.crawler.service import CrawlerService
from api.services.document import DocumentService
from api.services.rag.vector_store import QdrantVectorStore
from api.core.providers import get_embedding_manager, get_vector_store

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
        adapter=adapter,
    )


CrawlerServiceDep = Annotated[CrawlerService, Depends(get_crawler_service)]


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
        data=service.get_queue(),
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
    data = service.approve_queue_urls(payload=payload)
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
        data=service.clear_queue(),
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
        data=service.remove_queue_item(url),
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
    summary="Download or preview an artifact file (PDF, image) from a crawled page",
)
async def get_crawl_media_file(
    page_hash: str,
    media_type: str,
    filename: str,
):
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
