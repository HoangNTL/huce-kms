from pathlib import Path as FilePath
from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Path,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import RedirectResponse

from api.constants.enums import get_content_type_for_filename
from api.core.audit import write_audit_log
from api.core.config import settings
from api.core.dependencies import AdminUserDep, DatabaseDep, PaginationDep
from api.core.exceptions import BadRequestException, EntityNotFoundException
from api.core.providers import get_embedding_manager, get_vector_store
from api.repositories.category import CategoryRepository
from api.repositories.document import DocumentRepository
from api.repositories.document_chunk import DocumentChunkRepository
from api.schemas.common import BaseResponse, PaginatedData, PaginationMeta
from api.schemas.document import (
    DocumentDetailResponse,
    DocumentDownloadUrlResponse,
    DocumentPreviewResponse,
    DocumentResponse,
    DocumentUpdate,
)
from api.services.ai.managers.embedding_manager import EmbeddingManager
from api.services.document import DocumentService
from api.services.document_worker import schedule_document_indexing
from api.services.rag.vector_store import QdrantVectorStore
from api.services.storage import StorageService, get_storage_service

router = APIRouter()


def get_document_service(
    db: DatabaseDep,
    embedder: Annotated[EmbeddingManager, Depends(get_embedding_manager)],
    vector_store: Annotated[QdrantVectorStore, Depends(get_vector_store)],
    storage_service: Annotated[StorageService, Depends(get_storage_service)],
) -> DocumentService:
    document_repo = DocumentRepository(db)
    chunk_repo = DocumentChunkRepository(db)
    category_repo = CategoryRepository(db)
    return DocumentService(
        document_repo=document_repo,
        chunk_repo=chunk_repo,
        category_repo=category_repo,
        embedder=embedder,
        vector_store=vector_store,
        storage_service=storage_service,
    )


DocumentServiceDep = Annotated[DocumentService, Depends(get_document_service)]


@router.post(
    "/upload",
    response_model=BaseResponse[DocumentResponse],
    status_code=status.HTTP_202_ACCEPTED,
    summary="Upload a document and queue background RAG indexing (Admin only)",
)
async def upload_document(
    request: Request,
    admin_user: AdminUserDep,
    db: DatabaseDep,
    service: DocumentServiceDep,
    file: UploadFile = File(
        ...,
        description="Document file (.pdf, .txt, .md, .docx, .xlsx, .jpg, .jpeg, .png, .webp)",
    ),
    title: str | None = Form(None, description="Document display title (defaults to filename)"),
    category_id: UUID | None = Form(None, description="Category identifier"),
    chunk_strategy: str = Form("legal_structural", description="Chunking strategy: 'legal_structural' or 'recursive'"),
):
    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    file_bytes = await file.read(max_bytes + 1)
    file_name = file.filename or "unknown_document.pdf"
    doc_title = title.strip() if title and title.strip() else FilePath(file_name).stem

    document = await service.upload_and_process_document(
        file_bytes=file_bytes,
        file_name=file_name,
        title=doc_title,
        category_id=category_id,
        created_by_id=admin_user.id,
        chunk_strategy=chunk_strategy,
        run_in_background=True,
    )
    await write_audit_log(
        db,
        action="document.upload",
        user_id=admin_user.id,
        target_type="document",
        target_id=document.id,
        extra={
            "file_name": file_name,
            "title": doc_title,
            "chunk_strategy": chunk_strategy,
            "file_size": len(file_bytes),
        },
        request=request,
    )
    await db.commit()
    schedule_document_indexing(document_id=document.id, chunk_strategy=chunk_strategy)

    return BaseResponse(
        code="DOCUMENT_QUEUED",
        message="Document uploaded and queued for background processing.",
        data=document,
    )


@router.post(
    "/preview-upload",
    response_model=BaseResponse[DocumentPreviewResponse],
    status_code=status.HTTP_200_OK,
    summary="Extract upload content for review without storing or indexing",
)
async def preview_upload(
    admin_user: AdminUserDep,
    service: DocumentServiceDep,
    file: UploadFile = File(
        ...,
        description="Document file (.pdf, .txt, .md, .docx, .xlsx, .jpg, .jpeg, .png, .webp)",
    ),
):
    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    file_bytes = await file.read(max_bytes + 1)
    file_name = file.filename or "unknown_document.pdf"
    preview = await service.preview_upload(file_bytes=file_bytes, file_name=file_name)
    return BaseResponse(
        code="DOCUMENT_PREVIEWED",
        message="Document content extracted for review; no file was stored or indexed.",
        data=preview,
    )


@router.get(
    "",
    response_model=BaseResponse[PaginatedData[DocumentResponse]],
    include_in_schema=False,
)
@router.get(
    "/",
    response_model=BaseResponse[PaginatedData[DocumentResponse]],
    status_code=status.HTTP_200_OK,
    summary="List documents with pagination and filters",
)
async def list_documents(
    pagination: PaginationDep,
    service: DocumentServiceDep,
    category_id: UUID | None = Query(None, description="Filter by category ID"),
    status_filter: str | None = Query(None, alias="status", description="Filter by status (uploaded, pending, processing, indexed, failed)"),
    q: str | None = Query(None, description="Search keyword in title or filename"),
):
    items, total = await service.list_documents(
        skip=pagination.skip,
        limit=pagination.limit,
        category_id=category_id,
        status=status_filter,
        query=q,
    )

    return BaseResponse(
        message="Documents retrieved successfully.",
        data=PaginatedData(
            items=list(items),
            pagination=PaginationMeta.create(
                total=total,
                skip=pagination.skip,
                limit=pagination.limit,
            ),
        ),
    )


@router.get(
    "/raw/{object_key:path}",
    summary="Directly serve raw document file from storage",
)
async def get_raw_document_file(
    object_key: str,
    storage_service: Annotated[StorageService, Depends(get_storage_service)],
):
    normalized_key = object_key.lstrip("/").replace("\\", "/")
    if (
        not normalized_key.startswith("documents/")
        or ".." in normalized_key.split("/")
    ):
        raise BadRequestException(message="Invalid document storage key.")

    try:
        file_bytes = await storage_service.get_file(normalized_key)
    except FileNotFoundError:
        raise EntityNotFoundException(entity_name="File", entity_id=normalized_key)

    filename = FilePath(object_key).name
    content_type = get_content_type_for_filename(object_key)
    return Response(
        content=file_bytes,
        media_type=content_type,
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.get(
    "/{document_id}",
    response_model=BaseResponse[DocumentDetailResponse],
    status_code=status.HTTP_200_OK,
    summary="Get document details including text chunks",
)
async def get_document(
    document_id: Annotated[UUID, Path(description="Document unique identifier")],
    service: DocumentServiceDep,
):
    document = await service.get_document_detail(document_id)
    return BaseResponse(
        message="Document details retrieved successfully.",
        data=document,
    )

@router.delete(
    "/{document_id}/assets/{file_name}",
    response_model=BaseResponse[dict[str, str]],
    status_code=status.HTTP_200_OK,
    summary="Delete one image asset attached to a document (Admin only)",
)
async def delete_document_asset(
    request: Request,
    document_id: Annotated[UUID, Path(description="Document unique identifier")],
    file_name: Annotated[str, Path(min_length=1, max_length=255)],
    admin_user: AdminUserDep,
    db: DatabaseDep,
    service: DocumentServiceDep,
):
    await service.delete_document_asset(document_id, file_name)
    await write_audit_log(
        db,
        action="document.asset.delete",
        user_id=admin_user.id,
        target_type="document",
        target_id=document_id,
        extra={"file_name": file_name},
        request=request,
    )
    return BaseResponse(
        message="Đã xóa ảnh đính kèm.",
        data={"file_name": file_name},
    )


@router.patch(
    "/{document_id}",
    response_model=BaseResponse[DocumentResponse],
    status_code=status.HTTP_200_OK,
    summary="Update document title or category metadata (Admin only)",
)
async def update_document(
    request: Request,
    document_id: Annotated[UUID, Path(description="Document unique identifier")],
    payload: DocumentUpdate,
    admin_user: AdminUserDep,
    db: DatabaseDep,
    service: DocumentServiceDep,
):
    updated = await service.update_document(document_id, payload)
    if payload.is_deprecated is not None:
        await write_audit_log(
            db,
            action="document.deprecate",
            user_id=admin_user.id,
            target_type="document",
            target_id=document_id,
            extra={"is_deprecated": payload.is_deprecated},
            request=request,
        )
    return BaseResponse(
        message="Document updated successfully.",
        data=updated,
    )


@router.post(
    "/{document_id}/process",
    response_model=BaseResponse[DocumentResponse],
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue background processing or re-indexing for a document (Admin only)",
)
async def process_document(
    request: Request,
    document_id: Annotated[UUID, Path(description="Document unique identifier")],
    admin_user: AdminUserDep,
    db: DatabaseDep,
    service: DocumentServiceDep,
    force_ocr: bool = Query(
        False,
        description="Bypass OCR checkpoint cache and force fresh Vision OCR on scanned/corrupted PDF pages",
    ),
):
    queued = await service.process_document(document_id, run_in_background=True, force_ocr=force_ocr)
    await write_audit_log(
        db,
        action="document.reindex",
        user_id=admin_user.id,
        target_type="document",
        target_id=document_id,
        extra={"force_ocr": force_ocr},
        request=request,
    )
    await db.commit()
    schedule_document_indexing(document_id=document_id, force_ocr=force_ocr)
    return BaseResponse(
        code="DOCUMENT_QUEUED",
        message="Document queued for background RAG processing.",
        data=queued,
    )


@router.get(
    "/{document_id}/download-url",
    response_model=BaseResponse[DocumentDownloadUrlResponse],
    status_code=status.HTTP_200_OK,
    summary="Generate a presigned URL to download or view the original file",
)
async def get_document_download_url(
    document_id: Annotated[UUID, Path(description="Document unique identifier")],
    service: DocumentServiceDep,
    expiry_seconds: int = Query(3600, ge=60, le=86400, description="URL validity in seconds"),
):
    result = await service.get_document_download_url(document_id, expiry_seconds=expiry_seconds)
    return BaseResponse(
        message="Presigned download URL generated successfully.",
        data=result,
    )


@router.get(
    "/{document_id}/download",
    summary="Directly download original document file",
)
async def download_document(
    document_id: Annotated[UUID, Path(description="Document unique identifier")],
    service: DocumentServiceDep,
):
    url_info = await service.get_document_download_url(document_id)
    if url_info.download_url.startswith("http"):
        return RedirectResponse(
            url=url_info.download_url,
            status_code=status.HTTP_307_TEMPORARY_REDIRECT,
        )

    file_bytes, file_name, content_type = await service.get_document_file_bytes(document_id)
    return Response(
        content=file_bytes,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
    )


@router.delete(
    "/{document_id}",
    response_model=BaseResponse[None],
    status_code=status.HTTP_200_OK,
    summary="Delete a document, its chunks, vector embeddings, and physical file (Admin only)",
)
async def delete_document(
    request: Request,
    document_id: Annotated[UUID, Path(description="Document unique identifier")],
    admin_user: AdminUserDep,
    db: DatabaseDep,
    service: DocumentServiceDep,
):
    await service.delete_document(document_id)
    await write_audit_log(
        db,
        action="document.delete",
        user_id=admin_user.id,
        target_type="document",
        target_id=document_id,
        request=request,
    )
    return BaseResponse(
        message="Document and all associated vector embeddings deleted successfully.",
        data=None,
    )
