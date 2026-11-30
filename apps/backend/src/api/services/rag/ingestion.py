"""RAG document ingestion pipeline: parse -> clean -> chunk -> metadata enrichment -> incremental embed -> PG/Qdrant write."""

import logging
import re
import time
from typing import Any
from uuid import UUID

from api.constants.enums import DocumentStatus
from api.core.config import settings
from api.core.database import uuid7
from api.core.exceptions import BadRequestException, EntityNotFoundException
from api.models.document import Document
from api.models.document_chunk import DocumentChunk
from api.repositories.document import DocumentRepository
from api.repositories.document_chunk import DocumentChunkRepository
from api.services.ai.managers.embedding_manager import EmbeddingManager
from api.services.rag.chunker import BaseChunker, TextChunker
from api.services.rag.cleaner import TextCleaner
from api.services.rag.parser import DocumentParser
from api.services.rag.patterns import ATTACHED_FORM_PATTERN, extract_admin_metadata, extract_scope_metadata
from api.services.rag.vector_store import QdrantVectorStore
from api.services.storage import StorageService

logger = logging.getLogger("huce_kms.rag.ingestion")


class DocumentIngestionPipeline:
    """Orchestrates parsing/OCR, cleaning, chunking, metadata propagation, and PG/Qdrant indexing."""

    def __init__(
        self,
        document_repo: DocumentRepository,
        chunk_repo: DocumentChunkRepository,
        embedder: EmbeddingManager,
        vector_store: QdrantVectorStore,
        storage_service: StorageService,
        parser: DocumentParser | None = None,
        chunker: TextChunker | None = None,
    ):
        self.document_repo = document_repo
        self.chunk_repo = chunk_repo
        self.embedder = embedder
        self.vector_store = vector_store
        self.storage_service = storage_service
        self.parser = parser or DocumentParser()
        self.chunker = chunker or TextChunker(
            chunk_size=settings.CHUNK_SIZE,
            chunk_overlap=settings.CHUNK_OVERLAP,
        )

    @staticmethod
    def extract_doc_number_from_title(title: str) -> str | None:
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
    def classify_chunk_type(content: str, context: str, meta: dict[str, Any]) -> str:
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

    async def execute_indexing_pipeline(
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
                or self.extract_doc_number_from_title(document.title)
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
                meta["chunk_type"] = self.classify_chunk_type(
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

    async def process_document(
        self,
        document_id: UUID,
        chunk_strategy: str = "legal_structural",
        run_in_background: bool = False,
        force_ocr: bool = False,
    ) -> Document:
        """Load file bytes from storage and run the indexing pipeline (or mark PROCESSING if background)."""
        document = await self.document_repo.get_by_id(document_id)
        if not document:
            raise EntityNotFoundException(entity_name="Document", entity_id=document_id)

        if run_in_background:
            if document.status == DocumentStatus.PROCESSING:
                return document
            document.status = DocumentStatus.PROCESSING
            document.error_message = None
            return await self.document_repo.update(document)

        try:
            file_bytes = await self.storage_service.get_file(document.file_path)
        except Exception as storage_err:
            document.status = DocumentStatus.FAILED
            document.error_message = str(storage_err)
            await self.document_repo.update(document)
            raise

        return await self.execute_indexing_pipeline(
            document=document,
            file_bytes=file_bytes,
            file_name=document.file_name,
            chunk_strategy=chunk_strategy,
            force_ocr=force_ocr,
        )
