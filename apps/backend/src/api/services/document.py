import hashlib
import inspect
import logging
import re
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from api.constants.enums import (
    DocumentSourceType,
    DocumentStatus,
    get_content_type_for_filename,
)
from api.core.config import settings
from api.core.database import uuid7
from api.core.exceptions import (
    BadRequestException,
    ConflictException,
    EntityNotFoundException,
)
from api.models.document import Document
from api.repositories.category import CategoryRepository
from api.repositories.document import DocumentRepository
from api.repositories.document_chunk import DocumentChunkRepository
from api.schemas.document import (
    DocumentDetailResponse,
    DocumentDownloadUrlResponse,
    DocumentPreviewPage,
    DocumentPreviewResponse,
    DocumentResponse,
    DocumentUpdate,
)
from api.services.ai.managers.embedding_manager import EmbeddingManager
from api.services.rag.chunker import TextChunker
from api.services.rag.ingestion import DocumentIngestionPipeline
from api.services.rag.parser import DocumentParser
from api.services.rag.vector_store import QdrantVectorStore
from api.services.storage import StorageService, get_storage_service

logger = logging.getLogger("huce_kms.services.document")


class DocumentService:
    """Business logic service for document lifecycle management (CRUD, upload, governance sync)."""

    def __init__(
        self,
        document_repo: DocumentRepository,
        chunk_repo: DocumentChunkRepository,
        category_repo: CategoryRepository,
        embedder: EmbeddingManager,
        vector_store: QdrantVectorStore,
        storage_service: StorageService | None = None,
    ):
        self.document_repo = document_repo
        self.chunk_repo = chunk_repo
        self.category_repo = category_repo
        self.embedder = embedder
        self.vector_store = vector_store
        self.storage_service = storage_service or get_storage_service()
        self.parser = DocumentParser()
        self.chunker = TextChunker(
            chunk_size=settings.CHUNK_SIZE,
            chunk_overlap=settings.CHUNK_OVERLAP,
        )
        self.ingestion = DocumentIngestionPipeline(
            document_repo=self.document_repo,
            chunk_repo=self.chunk_repo,
            embedder=self.embedder,
            vector_store=self.vector_store,
            storage_service=self.storage_service,
            parser=self.parser,
            chunker=self.chunker,
        )

    @staticmethod
    def compute_sha256(data: bytes) -> str:
        """Compute SHA-256 hash of file content."""
        hasher = hashlib.sha256()
        hasher.update(data)
        return hasher.hexdigest()

    async def preview_upload(self, file_bytes: bytes, file_name: str) -> DocumentPreviewResponse:
        """Extract text for review without storing or indexing the uploaded file."""
        if not file_bytes:
            raise BadRequestException(message="Tệp tải lên đang trống.")

        max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
        if len(file_bytes) > max_bytes:
            raise BadRequestException(
                message=f"File size exceeds maximum allowed limit ({settings.MAX_UPLOAD_SIZE_MB}MB)."
            )

        clean_file_name = Path(file_name).name or "uploaded_file"
        suffix = Path(clean_file_name).suffix.lower()
        if suffix not in settings.ALLOWED_DOCUMENT_EXTENSIONS:
            allowed = ", ".join(settings.ALLOWED_DOCUMENT_EXTENSIONS)
            raise BadRequestException(
                message=f"Unsupported file format '{suffix}'. Allowed formats: {allowed}."
            )

        pages = await self.parser.parse_async(
            file_bytes=file_bytes,
            file_name=clean_file_name,
            enable_ocr=True,
            ocr_cache_key=self.compute_sha256(file_bytes),
            storage_service=self.storage_service,
        )
        preview_pages = [
            DocumentPreviewPage(
                page_number=int(page["page_number"]),
                text=str(page["text"]),
            )
            for page in pages
        ]
        preview_text = "\n\n".join(
            f"--- Trang {page.page_number} ---\n{page.text}" for page in preview_pages
        )
        return DocumentPreviewResponse(
            file_name=clean_file_name,
            file_size=len(file_bytes),
            pages=preview_pages,
            text=preview_text,
        )

    async def upload_and_process_document(
        self,
        file_bytes: bytes,
        file_name: str,
        title: str,
        category_id: UUID | None = None,
        created_by_id: UUID | None = None,
        chunk_strategy: str = "legal_structural",
        uploader_id: UUID | None = None,
        source_url: str | None = None,
        source_type: DocumentSourceType | str = DocumentSourceType.UPLOAD,
        run_in_background: bool = False,
        version: int = 1,
        parent_document_id: UUID | None = None,
        deduplication_hash: str | None = None,
    ) -> DocumentResponse:
        """Validate, store, and optionally index an uploaded document into PostgreSQL and Qdrant."""
        actual_creator_id = created_by_id or uploader_id
        # 1. Validate file extension
        suffix = Path(file_name).suffix.lower()
        if suffix not in settings.ALLOWED_DOCUMENT_EXTENSIONS:
            allowed = ", ".join(settings.ALLOWED_DOCUMENT_EXTENSIONS)
            raise BadRequestException(
                message=f"Unsupported file format '{suffix}'. Allowed formats: {allowed}."
            )

        # 2. Validate file size
        max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
        if len(file_bytes) > max_bytes:
            raise BadRequestException(
                message=f"File size exceeds maximum allowed limit ({settings.MAX_UPLOAD_SIZE_MB}MB)."
            )

        file_hash = (
            deduplication_hash
            if deduplication_hash is not None
            else self.compute_sha256(file_bytes)
        )

        # 3. Validate image OCR before opening a DB transaction
        if suffix in DocumentParser.IMAGE_SUFFIXES:
            await self.parser.parse_async(
                file_bytes=file_bytes,
                file_name=file_name,
                enable_ocr=True,
                ocr_cache_key=file_hash,
                storage_service=self.storage_service,
            )

        # 4. Validate category existence if provided
        if category_id is not None:
            category = await self.category_repo.get_by_id(category_id)
            if not category:
                raise EntityNotFoundException(entity_name="Category", entity_id=category_id)

        # 5. Check for duplicate document content via SHA-256
        existing = await self.document_repo.get_by_file_hash(file_hash)
        if existing:
            raise ConflictException(
                message=f"Document already exists in the system (ID: {existing.id}, Title: '{existing.title}')."
            )

        # 5. Save file to Object Storage (MinIO) or local fallback
        clean_file_name = Path(file_name).name or "document"
        if len(clean_file_name) > 255:
            clean_file_name = clean_file_name[: 255 - len(suffix)] + suffix
        clean_title = title.strip()
        if len(clean_title) > 255:
            clean_title = clean_title[:251] + "..."

        # Generate unified document ID & hierarchical object path:
        # documents/{source_type}/{YYYY}/{MM}/{document_id}/{clean_file_name}
        doc_id = uuid7()
        now = datetime.now(timezone.utc)
        resolved_source_type = (
            source_type
            if isinstance(source_type, DocumentSourceType)
            else DocumentSourceType.from_str(source_type)
        )
        source_dir = resolved_source_type.name_str
        object_key = f"documents/{source_dir}/{now.year:04d}/{now.month:02d}/{doc_id}/{clean_file_name}"

        content_type = get_content_type_for_filename(suffix)

        saved_file_key = await self.storage_service.upload_file(
            file_bytes=file_bytes,
            object_name=object_key,
            content_type=content_type,
        )

        # 6. Create preliminary Document record in PostgreSQL
        initial_status = DocumentStatus.PROCESSING if run_in_background else DocumentStatus.PENDING
        document = Document(
            id=doc_id,
            title=clean_title,
            file_name=clean_file_name,
            file_path=saved_file_key,
            file_size=len(file_bytes),
            file_type=suffix.lstrip("."),
            file_hash=file_hash,
            source_url=source_url,
            source_type=resolved_source_type,
            status=initial_status,
            category_id=category_id,
            created_by_id=actual_creator_id,
            total_pages=0,
            chunk_count=0,
            error_message=None,
            is_deprecated=False,
            version=max(1, version),
            parent_document_id=parent_document_id,
        )
        document = await self.document_repo.create(document)

        if run_in_background:
            return await self._build_document_response(document)

        # 7. Execute Ingestion Pipeline inline (Parsing -> Chunking -> Embedding -> Qdrant + DB Indexing)
        try:
            document = await self.ingestion.execute_indexing_pipeline(
                document=document,
                file_bytes=file_bytes,
                file_name=file_name,
                chunk_strategy=chunk_strategy,
            )
        except Exception:
            # Remove stored file to avoid orphaned storage on synchronous upload failure
            try:
                await self.storage_service.delete_file(saved_file_key)
            except Exception as cleanup_err:
                logger.warning("Could not delete stored file '%s': %s", saved_file_key, cleanup_err)
            raise

        return await self._build_document_response(document)

    async def _execute_indexing_pipeline(
        self,
        document: Document,
        file_bytes: bytes,
        file_name: str,
        chunk_strategy: str = "legal_structural",
        force_ocr: bool = False,
    ) -> Document:
        """Delegate indexing pipeline execution to DocumentIngestionPipeline."""
        return await self.ingestion.execute_indexing_pipeline(
            document=document,
            file_bytes=file_bytes,
            file_name=file_name,
            chunk_strategy=chunk_strategy,
            force_ocr=force_ocr,
        )

    async def _build_document_response(self, document: Document) -> DocumentResponse:
        """Validate and enrich DocumentResponse with presigned download URL."""
        refreshed = await self.document_repo.get_with_category(document.id)
        resp = DocumentResponse.model_validate(refreshed or document)
        try:
            resp.download_url = await self.storage_service.get_presigned_download_url(
                object_name=document.file_path,
                original_filename=document.file_name,
            )
        except Exception as url_err:
            logger.warning("Could not generate presigned download URL for doc id=%s: %s", document.id, url_err)
        return resp

    async def process_document(
        self,
        document_id: UUID,
        chunk_strategy: str = "legal_structural",
        run_in_background: bool = False,
        force_ocr: bool = False,
    ) -> DocumentResponse:
        """Parse, clean, chunk, embed, and index an already uploaded document into PostgreSQL and Qdrant."""
        document = await self.ingestion.process_document(
            document_id=document_id,
            chunk_strategy=chunk_strategy,
            run_in_background=run_in_background,
            force_ocr=force_ocr,
        )
        if (
            not run_in_background
            and document.status == DocumentStatus.INDEXED
            and getattr(document, "parent_document_id", None) is not None
        ):
            async def _deprecate_parent() -> None:
                parent_doc = await self.document_repo.get_by_id(document.parent_document_id)
                if parent_doc and not parent_doc.is_deprecated:
                    await self.update_document(
                        parent_doc.id,
                        DocumentUpdate(is_deprecated=True),
                    )
                    logger.info(
                        "Deprecated superseded parent document id=%s after indexing new version id=%s (v%d).",
                        parent_doc.id,
                        document.id,
                        getattr(document, "version", 1),
                    )

            try:
                session = getattr(self.document_repo, "session", None)
                begin_nested = getattr(session, "begin_nested", None)
                if callable(begin_nested) and not inspect.iscoroutinefunction(begin_nested):
                    async with begin_nested():
                        await _deprecate_parent()
                else:
                    await _deprecate_parent()
            except Exception as dep_err:
                logger.warning(
                    "Could not auto-deprecate parent document id=%s after indexing id=%s: %s",
                    document.parent_document_id,
                    document.id,
                    dep_err,
                )
        return await self._build_document_response(document)

    async def get_document_by_id(self, document_id: UUID) -> DocumentResponse:
        """Retrieve a document by ID with dynamic presigned download URL."""
        doc = await self.document_repo.get_with_category(document_id)
        if not doc:
            raise EntityNotFoundException(entity_name="Document", entity_id=document_id)
        return await self._build_document_response(doc)

    @staticmethod
    def _resolve_asset_prefix(file_path: str) -> str:
        """Validate a document storage key and return its normalized assets/ prefix."""
        normalized_file_key = file_path.replace("\\", "/").lstrip("/")
        if (
            not normalized_file_key.startswith("documents/")
            or ".." in normalized_file_key.split("/")
        ):
            raise BadRequestException(message="Document storage path is invalid.")

        parent_dir = str(Path(normalized_file_key).parent).replace("\\", "/")
        return f"{parent_dir}/assets/"

    async def get_document_detail(self, document_id: UUID) -> DocumentDetailResponse:
        """Retrieve document metadata and all associated text chunks with download URL, related docs, and assets."""
        doc = await self.document_repo.get_with_chunks(document_id)
        if not doc:
            raise EntityNotFoundException(entity_name="Document", entity_id=document_id)
        resp = DocumentDetailResponse.model_validate(doc)
        try:
            resp.download_url = await self.storage_service.get_presigned_download_url(
                object_name=doc.file_path,
                original_filename=doc.file_name,
            )
        except Exception as e:
            logger.warning("Could not attach presigned download_url for doc detail id=%s: %s", document_id, e)

        # 1. Look up related documents sharing the same source_url (e.g. attached PDFs)
        if doc.source_url:
            try:
                all_by_url = await self.document_repo.get_by_source_url(doc.source_url)
                related = [d for d in all_by_url if d.id != doc.id]
                resp.related_documents = [await self._build_document_response(r) for r in related]
            except Exception as e:
                logger.warning("Could not attach related documents for doc id=%s: %s", document_id, e)

        # 2. Look up assets stored under the document's asset prefix (MinIO assets)
        try:
            from api.schemas.document import DocumentAssetResponse

            asset_prefix = self._resolve_asset_prefix(doc.file_path)
            asset_keys = await self.storage_service.list_files_with_prefix(asset_prefix)
            asset_items: list[DocumentAssetResponse] = []
            for k in asset_keys:
                clean_name = Path(k).name
                ext = Path(k).suffix.lstrip(".").lower() or "bin"
                dl_url = await self.storage_service.get_presigned_download_url(k, original_filename=clean_name)
                asset_items.append(
                    DocumentAssetResponse(
                        file_name=clean_name,
                        file_type=ext,
                        download_url=dl_url,
                    )
                )
            resp.assets = asset_items
        except Exception as e:
            logger.warning("Could not attach assets for doc detail id=%s: %s", document_id, e)

        return resp

    async def delete_document_asset(self, document_id: UUID, file_name: str) -> None:
        """Delete one attached image from the document's own asset directory."""
        doc = await self.document_repo.get_by_id(document_id)
        if not doc:
            raise EntityNotFoundException(entity_name="Document", entity_id=document_id)

        if (
            not file_name
            or file_name in {".", ".."}
            or Path(file_name).name != file_name
            or "/" in file_name
            or "\\" in file_name
        ):
            raise BadRequestException(message="Invalid document asset filename.")

        asset_prefix = self._resolve_asset_prefix(doc.file_path)
        asset_key = f"{asset_prefix}{file_name}"
        try:
            await self.storage_service.delete_file_strict(asset_key)
        except FileNotFoundError as exc:
            raise EntityNotFoundException(
                entity_name="Document asset",
                message=f"Image asset '{file_name}' was not found for this document.",
            ) from exc
        except ValueError as exc:
            raise BadRequestException(message="Invalid document asset path.") from exc

        logger.info("Deleted asset '%s' from document id=%s", file_name, document_id)

    async def get_document_download_url(
        self, document_id: UUID, expiry_seconds: int = 3600
    ) -> DocumentDownloadUrlResponse:
        """Generate a presigned URL specifically for downloading or previewing a document."""
        doc = await self.document_repo.get_by_id(document_id)
        if not doc:
            raise EntityNotFoundException(entity_name="Document", entity_id=document_id)
        url = await self.storage_service.get_presigned_download_url(
            object_name=doc.file_path,
            expiry_seconds=expiry_seconds,
            original_filename=doc.file_name,
        )
        return DocumentDownloadUrlResponse(
            document_id=doc.id,
            file_name=doc.file_name,
            download_url=url,
            expires_in_seconds=expiry_seconds,
        )

    async def get_document_file_bytes(self, document_id: UUID) -> tuple[bytes, str, str]:
        """Retrieve the raw file bytes, filename, and content-type for a document."""
        doc = await self.document_repo.get_by_id(document_id)
        if not doc:
            raise EntityNotFoundException(entity_name="Document", entity_id=document_id)
        file_bytes = await self.storage_service.get_file(doc.file_path)
        content_type = get_content_type_for_filename(
            doc.file_name or doc.file_type,
            default="text/plain; charset=utf-8",
        )
        return file_bytes, doc.file_name, content_type

    async def list_documents(
        self,
        skip: int = 0,
        limit: int = 10,
        category_id: UUID | None = None,
        status: str | None = None,
        query: str | None = None,
    ) -> tuple[Sequence[DocumentResponse], int]:
        """List documents with pagination and filtering."""
        docs, total = await self.document_repo.search_with_count(
            skip=skip,
            limit=limit,
            category_id=category_id,
            status=status,
            query=query,
        )
        return [DocumentResponse.model_validate(d) for d in docs], total

    async def delete_document(self, document_id: UUID) -> None:
        """
        Soft-delete a document record and clean up associated search vectors.
        1. Hard-deletes vector points from Qdrant to ensure AI cannot retrieve deleted content.
        2. Retains the physical file in storage for compliance, audit, and recovery.
        3. Marks the document record as soft-deleted (deleted_at set) in PostgreSQL.
        """
        doc = await self.document_repo.get_by_id(document_id)
        if not doc:
            raise EntityNotFoundException(entity_name="Document", entity_id=document_id)

        # 1. Delete points in Qdrant Vector DB (prevent AI hallucinations / citation of deleted records)
        try:
            await self.vector_store.delete_by_document_id(document_id)
        except Exception as e:
            logger.warning("Failed to delete Qdrant points for document id=%s: %s", document_id, e)

        # 2. In soft-delete mode, physical storage file is preserved for retention/recovery

        # 3. Soft-delete Document record from PostgreSQL
        await self.document_repo.soft_delete(doc)
        logger.info("Soft-deleted document id=%s ('%s')", document_id, doc.title)

    async def restore_document(self, document_id: UUID) -> DocumentResponse:
        """
        Restore a soft-deleted document:
        1. Clears deleted_at in PostgreSQL.
        2. Re-indexes document chunks into Qdrant vector store.
        """
        doc = await self.document_repo.get_by_id(document_id, include_deleted=True)
        if not doc or doc.deleted_at is None:
            raise EntityNotFoundException(entity_name="Document", entity_id=document_id)

        if doc.file_hash and await self.document_repo.get_by_file_hash(doc.file_hash):
            raise ConflictException(
                message="An active document with the same content already exists."
            )

        # 1. Restore record in PostgreSQL
        await self.document_repo.restore(doc)

        # 2. Re-index chunks into Qdrant (embedding context + "\n" + content while keeping clean content payload)
        doc_with_chunks = await self.document_repo.get_with_chunks(document_id)
        if doc_with_chunks and doc_with_chunks.chunks:
            try:
                chunk_texts = [
                    f"{c.context}\n{c.content}".strip() if c.context else c.content
                    for c in doc_with_chunks.chunks
                ]
                embed_res = await self.embedder.embed_texts(chunk_texts)
                embeddings = embed_res.embeddings
                chunk_dicts = [
                    {
                        "id": str(c.id),
                        "document_id": str(doc.id),
                        "chunk_index": c.chunk_index,
                        "content": c.content,
                        "context": c.context,
                        "metadata": c.chunk_metadata or {},
                        "token_count": c.token_count,
                        "page_number": c.page_number,
                        "page_start": c.page_start,
                        "page_end": c.page_end,
                        "content_hash": c.content_hash,
                        "category_id": str(doc.category_id) if doc.category_id else None,
                        "title": doc.title,
                    }
                    for c in doc_with_chunks.chunks
                ]
                await self.vector_store.upsert_chunks(chunk_dicts, embeddings)
                logger.info(
                    "Re-indexed %d chunks into Qdrant for restored document id=%s",
                    len(chunk_dicts),
                    document_id,
                )
            except Exception as e:
                logger.warning("Failed to re-index Qdrant points during document restore id=%s: %s", document_id, e)

        updated_doc = await self.document_repo.get_with_category(document_id)
        return DocumentResponse.model_validate(updated_doc or doc)

    async def update_document(
        self, document_id: UUID, payload: DocumentUpdate
    ) -> DocumentResponse:
        """Update document metadata (title, category, governance fields) and sync to PostgreSQL + Qdrant."""
        doc = await self.document_repo.get_by_id(document_id)
        if not doc:
            raise EntityNotFoundException(entity_name="Document", entity_id=document_id)

        qdrant_payload: dict[str, Any] = {}

        # 1. Validate and update category if explicitly provided in payload
        if "category_id" in payload.model_fields_set:
            if payload.category_id is not None:
                cat = await self.category_repo.get_by_id(payload.category_id)
                if not cat:
                    raise EntityNotFoundException(entity_name="Category", entity_id=payload.category_id)
                doc.category_id = payload.category_id
                qdrant_payload["category_id"] = payload.category_id
            else:
                doc.category_id = None
                qdrant_payload["category_id"] = None

        # 2. Update title if explicitly provided in payload
        if "title" in payload.model_fields_set and payload.title is not None:
            clean_title = payload.title.strip()
            if not clean_title:
                raise BadRequestException(message="Tiêu đề tài liệu không được để trống.")
            doc.title = clean_title
            qdrant_payload["title"] = clean_title

        # 2b. Update governance & administrative metadata if explicitly provided
        chunk_meta_updates: dict[str, Any] = {}
        chunk_meta_deletes: list[str] = []
        if "is_deprecated" in payload.model_fields_set and payload.is_deprecated is not None:
            doc.is_deprecated = bool(payload.is_deprecated)
            qdrant_payload["is_deprecated"] = bool(payload.is_deprecated)
            chunk_meta_updates["is_deprecated"] = bool(payload.is_deprecated)

        if "doc_number" in payload.model_fields_set:
            val = (payload.doc_number or "").strip() or None
            doc.doc_number = val
            if val is not None:
                chunk_meta_updates["doc_number"] = val
            else:
                chunk_meta_deletes.append("doc_number")

        if "issued_date" in payload.model_fields_set:
            val = (payload.issued_date or "").strip() or None
            doc.issued_date = val
            if val is not None:
                chunk_meta_updates["issued_date"] = val
            else:
                chunk_meta_deletes.append("issued_date")

        # 3. Save to database
        await self.document_repo.update(doc)

        # 3b. Propagate governance metadata updates & deletions to existing PostgreSQL chunks
        if chunk_meta_updates or chunk_meta_deletes:
            existing_chunks = await self.chunk_repo.get_by_document_id(doc.id)
            for ch in existing_chunks:
                updated_meta = dict(ch.chunk_metadata or {})
                updated_meta.update(chunk_meta_updates)
                for del_key in chunk_meta_deletes:
                    updated_meta.pop(del_key, None)
                if "issued_date" in chunk_meta_updates:
                    ym = re.search(r"(19\d{2}|20\d{2})", str(chunk_meta_updates["issued_date"]))
                    if ym:
                        yr = ym.group(1)
                        updated_meta["years"] = list(dict.fromkeys([yr, *(updated_meta.get("years") or [])]))[:8]
                ch.chunk_metadata = updated_meta
            if getattr(self.chunk_repo, "session", None) is not None:
                await self.chunk_repo.session.flush()

        # 4. Sync Qdrant vector payload (top-level fields + nested metadata.<key> updates/deletes)
        if qdrant_payload:
            try:
                await self.vector_store.update_payload_by_document_id(
                    document_id=doc.id,
                    payload=qdrant_payload,
                )
            except Exception as e:
                logger.error(
                    "Failed to sync Qdrant top-level payload for document id=%s (fields=%s): %s. "
                    "Run scripts/backfill_qdrant_metadata.py to reconcile.",
                    document_id,
                    list(qdrant_payload.keys()),
                    e,
                )

        if chunk_meta_updates or chunk_meta_deletes:
            try:
                await self.vector_store.update_metadata_by_document_id(
                    document_id=doc.id,
                    metadata_updates=chunk_meta_updates or None,
                    delete_keys=chunk_meta_deletes or None,
                )
            except Exception as e:
                logger.error(
                    "Failed to sync Qdrant nested metadata for document id=%s (set=%s, delete=%s): %s. "
                    "Run scripts/backfill_qdrant_metadata.py to reconcile.",
                    document_id,
                    list(chunk_meta_updates.keys()),
                    chunk_meta_deletes,
                    e,
                )

        # 5. Fetch updated document with category populated
        updated_doc = await self.document_repo.get_with_category(document_id)
        return DocumentResponse.model_validate(updated_doc or doc)
