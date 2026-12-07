import asyncio
import logging
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

from api.constants.enums import CrawlSessionStatus
from api.core.config import settings
from api.core.database import async_session_factory
from api.repositories.crawl_queue_item import CrawlQueueItemRepository
from api.repositories.crawl_session import CrawlSessionRepository
from api.repositories.crawl_source import CrawlSourceRepository
from api.repositories.crawled_url import CrawledUrlRepository
from api.services.crawler.schemas import CrawlResult

logger = logging.getLogger("huce_kms.crawler.task_manager")


class CrawlTaskManager:
    """In-memory registry for managing background tasks."""

    def __init__(self) -> None:
        self._tasks: dict[str, asyncio.Task] = {}

    def register(self, session_id: str, task: asyncio.Task) -> None:
        """Register a background asyncio task associated with a crawl session."""
        self._tasks[session_id] = task

        def _cleanup(fut: asyncio.Future) -> None:
            if self._tasks.get(session_id) is fut:
                self._tasks.pop(session_id, None)

        task.add_done_callback(_cleanup)

    def cancel(self, session_id: str) -> bool:
        """Cancel an active crawl task by session ID."""
        task = self._tasks.get(session_id)
        if task and not task.done():
            task.cancel()
            logger.info("Signalled cancellation for crawl session: %s", session_id)
            return True
        return False

    def is_active(self, session_id: str) -> bool:
        """Check if a session task is currently running."""
        task = self._tasks.get(session_id)
        return task is not None and not task.done()

    def get_active_session_id(self) -> str | None:
        """Return the session_id of any currently active task, or None."""
        for s_id, task in list(self._tasks.items()):
            if not task.done():
                return s_id
        return None

    def get_active_session_ids(self) -> set[str]:
        """Return all session_ids with currently running background crawl tasks."""
        return {
            s_id
            for s_id, task in list(self._tasks.items())
            if task is not None and not task.done()
        }

    def clear(self, session_id: str, task: asyncio.Task | None = None) -> None:
        """Manually clear a finished task."""
        if task is not None and self._tasks.get(session_id) is not task:
            return
        self._tasks.pop(session_id, None)


crawl_task_manager = CrawlTaskManager()
ingestion_task_manager = CrawlTaskManager()


async def start_background_ingestion(
    session_id: str,
    category_id: UUID | None = None,
    auto_publish: bool = False,
    created_by_id: UUID | None = None,
) -> bool:
    """Claim a session and schedule its ingestion outside the request lifecycle."""
    async with async_session_factory() as db:
        claimed = await CrawlSessionRepository(db).start_ingestion(session_id)
    if not claimed:
        return False

    task = asyncio.create_task(
        run_background_ingestion(
            session_id=session_id,
            category_id=category_id,
            auto_publish=auto_publish,
            created_by_id=created_by_id,
        )
    )
    ingestion_task_manager.register(session_id, task)
    return True


async def run_background_ingestion(
    session_id: str,
    category_id: UUID | None = None,
    auto_publish: bool = False,
    created_by_id: UUID | None = None,
) -> None:
    """Ingest a session's crawl artifacts and persist task completion."""
    session_dir = Path(settings.CRAWLER_DATA_DIR) / "sessions" / session_id
    try:
        if not session_dir.is_dir():
            raise FileNotFoundError(f"Crawl artifacts for session '{session_id}' were not found.")

        from api.core.providers import get_embedding_manager, get_vector_store
        from api.repositories.category import CategoryRepository
        from api.repositories.document import DocumentRepository
        from api.repositories.document_chunk import DocumentChunkRepository
        from api.services.crawler.ingestion.adapter import CrawlIngestionAdapter
        from api.services.document import DocumentService

        async with async_session_factory() as ingest_db:
            doc_repo = DocumentRepository(ingest_db)
            chunk_repo = DocumentChunkRepository(ingest_db)
            cat_repo = CategoryRepository(ingest_db)
            doc_service = DocumentService(
                document_repo=doc_repo,
                chunk_repo=chunk_repo,
                category_repo=cat_repo,
                embedder=get_embedding_manager(),
                vector_store=get_vector_store(),
            )
            adapter = CrawlIngestionAdapter(
                document_service=doc_service,
                document_repo=doc_repo,
                category_repo=cat_repo,
            )
            summary = await adapter.ingest_session(
                session_dir=session_dir,
                category_id=category_id,
                auto_publish=auto_publish,
                created_by_id=created_by_id,
            )

        ingestion_status = "failed" if summary.failed else "completed"
        error_message = (
            f"{summary.failed} of {summary.total_documents} documents failed."
            if summary.failed
            else None
        )
        async with async_session_factory() as result_db:
            await CrawlSessionRepository(result_db).complete_ingestion(
                session_id,
                status=ingestion_status,
                error_message=error_message,
            )
        logger.info(
            "Background ingestion for session '%s' finished: %d succeeded, %d skipped, %d failed",
            session_id,
            summary.successful,
            summary.skipped,
            summary.failed,
        )
    except asyncio.CancelledError:
        async with async_session_factory() as result_db:
            await CrawlSessionRepository(result_db).complete_ingestion(
                session_id,
                status="interrupted",
                error_message="Background ingestion was cancelled.",
            )
        raise
    except Exception as exc:
        logger.exception("Background ingestion failed for session '%s'", session_id)
        try:
            async with async_session_factory() as result_db:
                await CrawlSessionRepository(result_db).complete_ingestion(
                    session_id,
                    status="failed",
                    error_message=str(exc),
                )
        except SQLAlchemyError:
            logger.exception("Could not persist ingestion failure for session '%s'", session_id)
    finally:
        ingestion_task_manager.clear(session_id, task=asyncio.current_task())


async def run_background_crawl_session(
    session_id: str,
    urls: list[str],
    max_concurrency: int = 2,
    auto_ingest: bool = False,
    auto_publish: bool = False,
    category_id: UUID | None = None,
    clear_queue: bool = False,
    created_by_id: UUID | None = None,
    source_domain: str | None = None,
    session_uuid: UUID | None = None,
    crawl_source_id: UUID | None = None,
) -> None:
    """
    Background worker function that runs independent of any HTTP request lifecycle.
    Opens dedicated database sessions for every update to prevent connection leaks.
    """
    start_time = time.perf_counter()
    logger.info("Starting background crawl session '%s' with %d URLs", session_id, len(urls))

    target_uuid = session_uuid

    if not source_domain and urls:
        try:
            source_domain = urlsplit(urls[0]).netloc.lower()
        except ValueError:
            source_domain = None

    # 1. Ensure persistent session in DB exists
    if not target_uuid:
        try:
            async with async_session_factory() as session:
                repo = CrawlSessionRepository(session)
                existing = await repo.get_by_session_id_str(session_id, load_items=False)
                if not existing:
                    new_sess = await repo.create_session(
                        session_id_str=session_id,
                        total_urls=len(urls),
                        source_domain=source_domain,
                        crawl_source_id=crawl_source_id,
                    )
                    target_uuid = new_sess.id
                else:
                    target_uuid = existing.id
        except SQLAlchemyError:
            logger.exception("Failed to ensure session '%s' in DB", session_id)

    # 2. Callback for real-time atomic progress update per finished URL
    async def _on_item_completed(item_res: CrawlResult, completed_count: int, total_count: int) -> None:
        is_succ = item_res.status in ("success", "partial")
        is_fail = item_res.status == "failed"
        item_dict = item_res.model_dump(mode="json")
        if not item_dict.get("page_hash") and item_res.artifact_dir:
            item_dict["page_hash"] = Path(str(item_res.artifact_dir)).name
        try:
            async with async_session_factory() as progress_session:
                if crawl_source_id is None:
                    await CrawlQueueItemRepository(progress_session).mark_crawled(item_res.url)
                crawled_url_repo = CrawledUrlRepository(progress_session)
                if item_res.not_modified:
                    await crawled_url_repo.record_not_modified(
                        url=item_res.url,
                        final_url=item_res.final_url or item_res.url,
                        etag=item_res.etag,
                        last_modified=item_res.last_modified,
                        status_code=item_res.http_status or 304,
                    )
                elif item_res.status in ("success", "partial"):
                    if item_res.content_hash and item_res.page_hash and item_res.final_url:
                        await crawled_url_repo.record_success(
                            url=item_res.url,
                            final_url=item_res.final_url,
                            etag=item_res.etag,
                            last_modified=item_res.last_modified,
                            content_hash=item_res.content_hash,
                            page_hash=item_res.page_hash,
                            status_code=item_res.http_status or 200,
                        )
                    else:
                        logger.warning(
                            "Skipping crawl validator update for '%s': successful result is missing crawl metadata",
                            item_res.url,
                        )
                p_repo = CrawlSessionRepository(progress_session)
                await p_repo.increment_progress(
                    session_id_str=session_id,
                    is_success=is_succ,
                    is_fail=is_fail,
                )
                await p_repo.save_item_result(
                    session_id_str=session_id,
                    item_dict=item_dict,
                    session_id_uuid=target_uuid,
                )
        except SQLAlchemyError:
            logger.exception(
                "Could not persist progress for item '%s' in session '%s'",
                item_res.url,
                session_id,
            )

    from api.services.crawler.core.engine import CrawlerCoreEngine
    engine = CrawlerCoreEngine(base_data_dir=Path(settings.CRAWLER_DATA_DIR))
    source_error: str | None = None

    try:
        # 3. Execute batch crawl with bounded concurrency and progress callback
        async with async_session_factory() as validator_session:
            conditional_headers_by_url = await CrawledUrlRepository(
                validator_session
            ).get_conditional_headers_for_urls(urls)

        batch_result = await engine.crawl_batch(
            urls=urls,
            max_concurrency=max_concurrency,
            session_id=session_id,
            on_item_completed=_on_item_completed,
            conditional_headers_by_url=conditional_headers_by_url,
        )

        duration = round(time.perf_counter() - start_time, 2)

        # 4. Mark completed in DB
        async with async_session_factory() as complete_session:
            c_repo = CrawlSessionRepository(complete_session)
            await c_repo.complete_session(
                session_id_str=session_id,
                status=CrawlSessionStatus.COMPLETED,
                duration_seconds=duration,
            )

        logger.info(
            "Crawl session '%s' completed: %d/%d succeeded in %.2fs",
            session_id,
            batch_result.successful,
            batch_result.total_urls,
            duration,
        )

        # 5. Optional auto-ingestion into Knowledge Base (PostgreSQL / Qdrant)
        if auto_ingest:
            try:
                started = await start_background_ingestion(
                    session_id=session_id,
                    category_id=category_id,
                    auto_publish=auto_publish,
                    created_by_id=created_by_id,
                )
                if not started:
                    logger.warning("Could not schedule auto-ingestion for session '%s'", session_id)
            except Exception:
                logger.exception("Could not schedule auto-ingestion for session '%s'", session_id)

        # 6. Clear approved queue if requested
        if clear_queue:
            try:
                async with async_session_factory() as queue_session:
                    await CrawlQueueItemRepository(queue_session).clear_approved_items()
                    await queue_session.commit()
            except SQLAlchemyError:
                logger.exception("Could not clear approved queue after session '%s'", session_id)

    except asyncio.CancelledError:
        source_error = "Scheduled crawl was cancelled."
        duration = round(time.perf_counter() - start_time, 2)
        logger.warning("Crawl session '%s' was cancelled after %.2fs", session_id, duration)
        try:
            async with async_session_factory() as cancel_session:
                cancel_repo = CrawlSessionRepository(cancel_session)
                await cancel_repo.complete_session(
                    session_id_str=session_id,
                    status=CrawlSessionStatus.CANCELLED,
                    duration_seconds=duration,
                    error_message="Phiên thu thập bị hủy bởi người dùng.",
                )
        except SQLAlchemyError:
            logger.exception("Could not write CANCELLED status for session '%s'", session_id)
        raise

    except Exception as exc:
        source_error = str(exc)
        duration = round(time.perf_counter() - start_time, 2)
        logger.exception("Crawl session '%s' failed unexpectedly", session_id)
        try:
            async with async_session_factory() as err_session:
                err_repo = CrawlSessionRepository(err_session)
                await err_repo.complete_session(
                    session_id_str=session_id,
                    status=CrawlSessionStatus.FAILED,
                    duration_seconds=duration,
                    error_message=str(exc),
                )
        except SQLAlchemyError:
            logger.exception("Could not write FAILED status for session '%s'", session_id)

    finally:
        crawl_task_manager.clear(session_id, task=asyncio.current_task())
        if crawl_source_id is not None:
            try:
                async with async_session_factory() as source_session:
                    await CrawlSourceRepository(source_session).record_crawl_result(
                        crawl_source_id,
                        completed_at=datetime.now(UTC),
                        error_message=source_error,
                    )
                    await source_session.commit()
            except SQLAlchemyError:
                logger.exception(
                    "Could not persist scheduled source result for session '%s'",
                    session_id,
                )
