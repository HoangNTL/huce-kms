"""Bounded background worker for asynchronous document OCR, chunking, and vector indexing."""

import asyncio
import logging
from uuid import UUID

from api.constants.enums import DocumentStatus
from api.core.database import async_session_factory

logger = logging.getLogger("huce_kms.services.document_worker")

# Single process-wide task registry & concurrency semaphore (never duplicated elsewhere)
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
    from api.core.exceptions import AppException
    from api.core.providers import get_embedding_manager, get_vector_store
    from api.repositories.category import CategoryRepository
    from api.repositories.document import DocumentRepository
    from api.repositories.document_chunk import DocumentChunkRepository
    from api.services.document import DocumentService
    from api.services.storage import get_storage_service

    async with _get_indexing_semaphore():
        async with async_session_factory() as session:
            doc_repo = DocumentRepository(session)
            chunk_repo = DocumentChunkRepository(session)
            cat_repo = CategoryRepository(session)
            service = DocumentService(
                document_repo=doc_repo,
                chunk_repo=chunk_repo,
                category_repo=cat_repo,
                embedder=get_embedding_manager(),
                vector_store=get_vector_store(),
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


def is_document_indexing_active(document_id: UUID) -> bool:
    """Return True if a background indexing task is currently running for `document_id`."""
    task = _background_indexing_tasks.get(document_id)
    return task is not None and not task.done()


def get_active_indexing_document_ids() -> set[UUID]:
    """Return all document IDs whose background indexing tasks are currently running."""
    return {
        doc_id
        for doc_id, task in list(_background_indexing_tasks.items())
        if task is not None and not task.done()
    }
