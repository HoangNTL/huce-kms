import asyncio
import hashlib
import logging
import re
import time
import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from api.constants.enums import DocumentSourceType, DocumentStatus, get_content_type_for_filename
from api.core.config import settings
from api.core.database import async_session_factory, uuid7
from api.core.exceptions import (
    BadRequestException,
    ConflictException,
    EntityNotFoundException,
)
from api.models.document import Document
from api.models.document_chunk import DocumentChunk
from api.repositories.category import CategoryRepository
from api.repositories.document import DocumentRepository
from api.repositories.document_chunk import DocumentChunkRepository
from api.schemas.document import (
    DocumentDetailResponse,
    DocumentDownloadUrlResponse,
    DocumentResponse,
    DocumentUpdate,
)
from api.services.ai.managers.embedding_manager import EmbeddingManager
from api.services.rag.chunker import BaseChunker, TextChunker
from api.services.rag.cleaner import TextCleaner
from api.services.rag.parser import DocumentParser
from api.services.rag.patterns import ATTACHED_FORM_PATTERN, extract_admin_metadata, extract_scope_metadata
from api.services.rag.vector_store import QdrantVectorStore
from api.services.storage import StorageService, get_storage_service

logger = logging.getLogger("huce_kms.services.document")


class DocumentService:
    """Business logic service for document lifecycle management and RAG ingestion pipeline."""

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

    @staticmethod
    def compute_sha256(data: bytes) -> str:
        """Compute SHA-256 hash of file content."""
        hasher = hashlib.sha256()
        hasher.update(data)
        return hasher.hexdigest()

    @staticmethod
    def _extract_doc_number_from_title(title: str) -> str | None:
        """Fallback extraction of official document numbers (e.g. '924/QĐ-ĐHXDHN', '400/TB-ĐHXDHN') from title."""
        if not title:
            return None
        m = re.search(r"\b(\d{1,5}/[A-Za-zÀ-ỸĐ0-9\-]+)\b", title)
        if m:
            return m.group(1)
        m2 = re.search(r"\b(QĐ|TB)\s+(\d{1,5})\b", title, re.IGNORECASE)
        if m2:
            return f"{m2.group(2)}/{m2.group(1).upper()}"
        return None

    @staticmethod
    def _classify_chunk_type(content: str, context: str, meta: dict[str, Any]) -> str:
        """Assign standardized chunk_type: preamble | toc | appendix_form | table | body."""
        existing = meta.get("chunk_type")
        if existing in ("preamble", "toc", "appendix_form", "table"):
            return str(existing)

        first_line = content.strip().split("\n")[0].strip() if content else ""
        ctx_lower = (context or "").lower()
        title_lower = str(meta.get("article_title") or "").lower()
        form_keywords = (
            "mẫu ", "biểu mẫu", "phiếu ", "đơn đề nghị", "đơn xin", "bản cam kết",
            "lý lịch", "biên bản", "bản nhận xét", "bìa luận án", "mẫu bìa",
            "mẫu kế hoạch", "bản kê khai", "giấy đề nghị", "tờ trình",
        )
        if meta.get("appendix_no") is not None:
            if (
                any(k in ctx_lower or k in title_lower for k in form_keywords)
                or ATTACHED_FORM_PATTERN.match(first_line)
                or "……" in content
                or "......" in content
            ):
                return "appendix_form"
        elif ATTACHED_FORM_PATTERN.match(first_line):
            return "appendix_form"

        if BaseChunker.is_markdown_table(content):
            return "table"
        return "body"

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

        # 3. Validate category existence if provided
        if category_id is not None:
            category = await self.category_repo.get_by_id(category_id)
            if not category:
                raise EntityNotFoundException(entity_name="Category", entity_id=category_id)

        # 4. Check for duplicate document content via SHA-256
        file_hash = self.compute_sha256(file_bytes)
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

        # 5. Generate unified document ID & hierarchical object path:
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
        )
        document = await self.document_repo.create(document)

        if run_in_background:
            return await self._build_document_response(document)

        # 7. Execute Ingestion Pipeline inline (Parsing -> Chunking -> Embedding -> Qdrant + DB Indexing)
        try:
            document = await self._execute_indexing_pipeline(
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
        """Execute OCR/parsing, text cleaning, chunking, incremental embedding, and Qdrant/PostgreSQL indexing."""
        started_at = time.perf_counter()
        had_existing_chunks = (document.chunk_count or 0) > 0
        document.status = DocumentStatus.PROCESSING
        await self.document_repo.update(document)
        logger.info(
            "Starting indexing pipeline for document id=%s ('%s', type=%s, strategy=%s, force_ocr=%s).",
            document.id,
            document.title,
            document.file_type,
            chunk_strategy,
            force_ocr,
        )

        vectors_dirty = False
        try:
            # Step 1: Parse raw text pages (reusing per-page OCR checkpoint cache unless force_ocr=True)
            t0 = time.perf_counter()
            raw_pages = await self.parser.parse_async(
                file_bytes,
                file_name,
                enable_ocr=True,
                ocr_cache_key=document.file_hash,
                storage_service=self.storage_service,
                ignore_ocr_cache=force_ocr,
            )
            total_pages = len(raw_pages)

            # Step 2: Clean and normalize text
            cleaned_pages = TextCleaner.clean_pages(raw_pages)
            valid_pages = [p for p in cleaned_pages if str(p.get("cleaned_text", "")).strip()]
            if not valid_pages:
                raise BadRequestException(
                    message="Không tìm thấy nội dung văn bản hợp lệ trong tài liệu để trích xuất."
                )

            # Step 3: Chunk using structural legal strategy or configured strategy
            raw_chunks = TextChunker.chunk_with_strategy(
                pages=valid_pages,
                strategy=chunk_strategy,
                document_title=document.title,
                chunk_size=settings.CHUNK_SIZE,
                chunk_overlap=settings.CHUNK_OVERLAP,
            )
            if not raw_chunks:
                raise BadRequestException(
                    message="No extractable text content found in document."
                )
            parse_elapsed = time.perf_counter() - t0

            # Abort cleanly before embedding if document was soft-deleted while parsing/OCR ran
            if not await self.document_repo.is_active(document.id):
                logger.info(
                    "Document id=%s was deleted during background indexing; aborting chunk write.",
                    document.id,
                )
                return document

            # Resolve document-level administrative metadata (manual override > preamble > first chunk text > title)
            preamble_meta = (raw_chunks[0].get("metadata") or {}) if raw_chunks else {}
            first_admin_meta = extract_admin_metadata(str(raw_chunks[0].get("content") or "")) if raw_chunks else {}

            resolved_doc_number = (
                (document.doc_number or "").strip()
                or str(preamble_meta.get("doc_number") or "").strip()
                or first_admin_meta.get("doc_number")
                or self._extract_doc_number_from_title(document.title)
                or None
            )
            resolved_issued_date = (
                (document.issued_date or "").strip()
                or str(preamble_meta.get("issued_date") or "").strip()
                or first_admin_meta.get("issued_date")
                or None
            )
            if resolved_doc_number and not document.doc_number:
                document.doc_number = resolved_doc_number
            if resolved_issued_date and not document.issued_date:
                document.issued_date = resolved_issued_date

            # Extract document-level scope from title + issued_date (avoid polluting with cited law years)
            doc_scope = extract_scope_metadata(document.title)
            if resolved_issued_date:
                year_match = re.search(r"(19\d{2}|20\d{2})", resolved_issued_date)
                if year_match:
                    issued_year = year_match.group(1)
                    doc_scope["years"] = list(
                        dict.fromkeys([issued_year, *(doc_scope.get("years") or [])])
                    )[:8]

            # Assign UUIDv7 to each chunk (for 1-1 mapping with Qdrant Point IDs)
            chunks_with_id = []
            for c in raw_chunks:
                chunk_dict = dict(c)
                chunk_dict["id"] = uuid7()
                chunk_dict["document_id"] = document.id
                chunk_dict["title"] = document.title
                chunk_dict["category_id"] = document.category_id
                chunk_dict["is_deprecated"] = bool(document.is_deprecated)
                meta = dict(chunk_dict.get("metadata") or {})
                if resolved_doc_number:
                    meta["doc_number"] = resolved_doc_number
                if resolved_issued_date:
                    meta["issued_date"] = resolved_issued_date
                meta["is_deprecated"] = bool(document.is_deprecated)
                meta["chunk_type"] = self._classify_chunk_type(
                    content=chunk_dict.get("content", ""),
                    context=chunk_dict.get("context", ""),
                    meta=meta,
                )
                chunk_scope = extract_scope_metadata(chunk_dict.get("content", ""))
                for scope_key in ("cohorts", "academic_years", "years"):
                    merged_vals = list(
                        dict.fromkeys(
                            [
                                *(meta.get(scope_key) or []),
                                *(chunk_scope.get(scope_key) or []),
                                *(doc_scope.get(scope_key) or []),
                            ]
                        )
                    )
                    if merged_vals:
                        meta[scope_key] = merged_vals[:8]
                chunk_dict["metadata"] = meta
                chunks_with_id.append(chunk_dict)

            # Step 4: Reuse unchanged Qdrant vectors by content_hash and embed only new/changed chunks
            t_embed = time.perf_counter()
            reusable_vectors: dict[str, list[float]] = {}
            if had_existing_chunks:
                try:
                    fetched = await self.vector_store.get_vectors_by_document_id(document.id)
                    if isinstance(fetched, dict):
                        reusable_vectors = fetched
                except Exception as reuse_err:
                    logger.warning(
                        "Could not fetch reusable vectors for document id=%s: %s",
                        document.id,
                        reuse_err,
                    )

            texts_to_embed: list[str] = []
            embed_positions: list[int] = []
            staged_embeddings: list[list[float] | None] = [None] * len(chunks_with_id)
            for idx, c in enumerate(chunks_with_id):
                c_hash = c.get("content_hash")
                if c_hash and c_hash in reusable_vectors:
                    staged_embeddings[idx] = reusable_vectors[c_hash]
                else:
                    text = f"{c['context']}\n{c['content']}".strip() if c.get("context") else c["content"]
                    texts_to_embed.append(text)
                    embed_positions.append(idx)

            if texts_to_embed:
                new_embeddings = await self.embedder.generate_embeddings_batch(texts_to_embed)
                for pos, vec in zip(embed_positions, new_embeddings, strict=True):
                    staged_embeddings[pos] = vec

            embeddings: list[list[float]] = [vec for vec in staged_embeddings if vec is not None]
            reused_count = len(chunks_with_id) - len(texts_to_embed)
            embed_elapsed = time.perf_counter() - t_embed

            # Re-check PostgreSQL directly before replacing Qdrant/DB in case soft-delete committed during embedding
            if not await self.document_repo.is_active(document.id):
                logger.info(
                    "Document id=%s was deleted during embedding; aborting vector upsert.",
                    document.id,
                )
                return document

            # Step 5: Replace previous chunks & Qdrant vectors atomically once new embeddings succeed
            deleted_chunks = await self.chunk_repo.delete_by_document_id(document.id)
            vectors_dirty = True
            if had_existing_chunks or (deleted_chunks or 0) > 0:
                try:
                    await self.vector_store.delete_by_document_id(document.id)
                except Exception as qdrant_err:
                    logger.warning("Could not delete vector points for document id=%s: %s", document.id, qdrant_err)
            await self.vector_store.upsert_chunks(chunks_with_id, embeddings)

            # Step 6: Persist chunks to PostgreSQL
            db_chunks = [
                DocumentChunk(
                    id=c["id"],
                    document_id=document.id,
                    chunk_index=c["chunk_index"],
                    content=c["content"],
                    context=c.get("context") or None,
                    chunk_metadata=c.get("metadata") or {},
                    page_number=c.get("page_start", c.get("page_number", 1)),
                    page_start=c.get("page_start", c.get("page_number", 1)),
                    page_end=c.get("page_end", c.get("page_number", 1)),
                    token_count=c["token_count"],
                    content_hash=c.get("content_hash"),
                )
                for c in chunks_with_id
            ]
            await self.chunk_repo.create_bulk(db_chunks)

            # Step 7: Mark document as successfully indexed
            document.status = DocumentStatus.INDEXED
            document.total_pages = total_pages
            document.chunk_count = len(chunks_with_id)
            document.error_message = None
            document = await self.document_repo.update(document)

            logger.info(
                "Document id=%s ('%s') indexed: %d chunks (%d reused, %d embedded), %d pages (parse=%.2fs, embed=%.2fs, total=%.2fs).",
                document.id,
                document.title,
                document.chunk_count,
                reused_count,
                len(texts_to_embed),
                document.total_pages,
                parse_elapsed,
                embed_elapsed,
                time.perf_counter() - started_at,
            )
            return document

        except Exception as e:
            logger.error("Failed to process document id=%s: %s", document.id, e)
            if vectors_dirty:
                try:
                    await self.vector_store.delete_by_document_id(document.id)
                except Exception as qdrant_err:
                    logger.warning("Could not delete vector points for document id=%s: %s", document.id, qdrant_err)

            try:
                document.status = DocumentStatus.FAILED
                document.error_message = str(e)
                await self.document_repo.update(document)
            except Exception as db_err:
                logger.warning("Could not update FAILED status directly for document id=%s: %s", document.id, db_err)
            raise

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
        document = await self.document_repo.get_by_id(document_id)
        if not document:
            raise EntityNotFoundException(entity_name="Document", entity_id=document_id)

        if run_in_background:
            if document.status == DocumentStatus.PROCESSING:
                return await self._build_document_response(document)
            document.status = DocumentStatus.PROCESSING
            document.error_message = None
            document = await self.document_repo.update(document)
            return await self._build_document_response(document)

        try:
            file_bytes = await self.storage_service.get_file(document.file_path)
        except Exception as storage_err:
            document.status = DocumentStatus.FAILED
            document.error_message = str(storage_err)
            await self.document_repo.update(document)
            raise

        document = await self._execute_indexing_pipeline(
            document=document,
            file_bytes=file_bytes,
            file_name=document.file_name,
            chunk_strategy=chunk_strategy,
            force_ocr=force_ocr,
        )
        return await self._build_document_response(document)

    async def get_document_by_id(self, document_id: UUID) -> DocumentResponse:
        """Retrieve a document by ID with dynamic presigned download URL."""
        doc = await self.document_repo.get_with_category(document_id)
        if not doc:
            raise EntityNotFoundException(entity_name="Document", entity_id=document_id)
        return await self._build_document_response(doc)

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

            parent_dir = str(Path(doc.file_path).parent).replace("\\", "/")
            asset_prefix = f"{parent_dir}/assets/"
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
        """Update document metadata (title and/or category) and sync to Qdrant."""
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


_background_indexing_tasks: dict[UUID, asyncio.Task] = {}
_background_indexing_semaphore: asyncio.Semaphore | None = None


def _get_indexing_semaphore() -> asyncio.Semaphore:
    global _background_indexing_semaphore
    if _background_indexing_semaphore is None:
        _background_indexing_semaphore = asyncio.Semaphore(2)
    return _background_indexing_semaphore


async def run_background_document_indexing(
    document_id: UUID,
    chunk_strategy: str = "legal_structural",
    force_ocr: bool = False,
) -> None:
    """Execute document OCR, chunking, and vector indexing in a bounded background session."""
    from api.repositories.category import CategoryRepository
    from api.repositories.document import DocumentRepository
    from api.repositories.document_chunk import DocumentChunkRepository
    from api.services.ai.managers.embedding_manager import EmbeddingManager
    from api.services.rag.vector_store import QdrantVectorStore
    from api.services.storage import get_storage_service

    async with _get_indexing_semaphore():
        vector_store = QdrantVectorStore()
        try:
            async with async_session_factory() as session:
                doc_repo = DocumentRepository(session)
                chunk_repo = DocumentChunkRepository(session)
                cat_repo = CategoryRepository(session)
                service = DocumentService(
                    document_repo=doc_repo,
                    chunk_repo=chunk_repo,
                    category_repo=cat_repo,
                    embedder=EmbeddingManager(),
                    vector_store=vector_store,
                    storage_service=get_storage_service(),
                )
                try:
                    await service.process_document(
                        document_id=document_id,
                        chunk_strategy=chunk_strategy,
                        run_in_background=False,
                        force_ocr=force_ocr,
                    )
                    await session.commit()
                except Exception as exc:
                    from api.core.exceptions import AppException
                    logger.error(
                        "Background indexing failed for document id=%s: %s",
                        document_id,
                        exc,
                        exc_info=not isinstance(exc, AppException),
                    )
                    await session.rollback()
                    try:
                        doc_row = await service.document_repo.get_by_id(document_id)
                        if doc_row is not None:
                            doc_row.status = DocumentStatus.FAILED
                            doc_row.error_message = str(exc)
                            await service.document_repo.update(doc_row)
                            await session.commit()
                    except Exception as status_err:
                        await session.rollback()
                        logger.error(
                            "Could not persist FAILED status after rollback for document id=%s: %s",
                            document_id,
                            status_err,
                        )
        finally:
            await vector_store.close()


def schedule_document_indexing(
    document_id: UUID,
    chunk_strategy: str = "legal_structural",
    force_ocr: bool = False,
) -> asyncio.Task:
    """Schedule background document indexing and retain task reference until completion."""
    existing = _background_indexing_tasks.get(document_id)
    if existing and not existing.done():
        return existing

    task = asyncio.create_task(
        run_background_document_indexing(
            document_id=document_id,
            chunk_strategy=chunk_strategy,
            force_ocr=force_ocr,
        )
    )
    _background_indexing_tasks[document_id] = task
    task.add_done_callback(lambda _t: _background_indexing_tasks.pop(document_id, None))
    return task
