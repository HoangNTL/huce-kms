import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from api.services.crawler.task_manager import CrawlTaskManager


class TestCrawlTaskManager(unittest.TestCase):
    def test_register_and_cancel_task(self):
        manager = CrawlTaskManager()
        mock_task = MagicMock()
        mock_task.done.return_value = False

        manager.register("sess_123", mock_task)
        self.assertTrue(manager.is_active("sess_123"))
        self.assertEqual(manager.get_active_session_id(), "sess_123")

        # Cancel active task
        self.assertTrue(manager.cancel("sess_123"))
        mock_task.cancel.assert_called_once()

        # Task marks as done
        mock_task.done.return_value = True
        self.assertFalse(manager.is_active("sess_123"))

    def test_cancel_non_existent(self):
        manager = CrawlTaskManager()
        self.assertFalse(manager.cancel("unknown_sess"))
        self.assertIsNone(manager.get_active_session_id())

    def test_reregistered_task_is_not_removed_by_previous_task_cleanup_or_clear(self):
        manager = CrawlTaskManager()
        callbacks: list[object] = []

        task_one = MagicMock()
        task_one.done.return_value = False
        task_one.add_done_callback.side_effect = callbacks.append

        task_two = MagicMock()
        task_two.done.return_value = False
        task_two.add_done_callback.side_effect = callbacks.append

        manager.register("sess_retry", task_one)
        manager.register("sess_retry", task_two)

        # Previous task finishing or clearing itself must not evict task_two
        callbacks[0](task_one)
        manager.clear("sess_retry", task=task_one)
        self.assertTrue(manager.is_active("sess_retry"))
        self.assertEqual(manager.get_active_session_id(), "sess_retry")

        # Current task finishing does remove itself
        callbacks[1](task_two)
        self.assertFalse(manager.is_active("sess_retry"))
        self.assertIsNone(manager.get_active_session_id())


class TestBackgroundIngestion(unittest.IsolatedAsyncioTestCase):
    async def test_start_background_ingestion_claims_and_registers_task(self):
        from api.services.crawler import task_manager

        db = object()
        session_context = AsyncMock()
        session_context.__aenter__.return_value = db
        repo = MagicMock()
        repo.start_ingestion = AsyncMock(return_value=True)
        fake_task = MagicMock()

        def fake_create_task(coro):
            coro.close()
            return fake_task

        with (
            patch.object(task_manager, "async_session_factory", return_value=session_context),
            patch.object(task_manager, "CrawlSessionRepository", return_value=repo),
            patch.object(task_manager.asyncio, "create_task", side_effect=fake_create_task),
            patch.object(task_manager.ingestion_task_manager, "register") as register,
        ):
            scheduled = await task_manager.start_background_ingestion("batch_123")

        self.assertTrue(scheduled)
        repo.start_ingestion.assert_awaited_once_with("batch_123")
        register.assert_called_once_with("batch_123", fake_task)

    async def test_background_ingestion_persists_failed_summary(self):
        from api.services.crawler import task_manager

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "sessions" / "batch_123").mkdir(parents=True)
            contexts = []
            for _ in range(2):
                context = AsyncMock()
                context.__aenter__.return_value = object()
                contexts.append(context)

            adapter = MagicMock()
            adapter.ingest_session = AsyncMock(
                return_value=SimpleNamespace(
                    failed=1,
                    total_documents=2,
                    successful=1,
                    skipped=0,
                )
            )
            session_repo = MagicMock()
            session_repo.complete_ingestion = AsyncMock()

            with (
                patch.object(task_manager.settings, "CRAWLER_DATA_DIR", tmp),
                patch.object(task_manager, "async_session_factory", side_effect=contexts.pop),
                patch(
                    "api.core.providers.get_embedding_manager",
                    return_value=object(),
                ),
                patch("api.core.providers.get_vector_store", return_value=object()),
                patch("api.repositories.category.CategoryRepository"),
                patch("api.repositories.document.DocumentRepository"),
                patch("api.repositories.document_chunk.DocumentChunkRepository"),
                patch("api.services.document.DocumentService"),
                patch(
                    "api.services.crawler.ingestion.adapter.CrawlIngestionAdapter",
                    return_value=adapter,
                ),
                patch.object(task_manager, "CrawlSessionRepository", return_value=session_repo),
            ):
                await task_manager.run_background_ingestion("batch_123")

            session_repo.complete_ingestion.assert_awaited_once_with(
                "batch_123",
                status="failed",
                error_message="1 of 2 documents failed.",
            )


class TestScheduledCrawlQueueIsolation(unittest.IsolatedAsyncioTestCase):
    async def test_scheduled_session_does_not_mutate_the_approved_queue(self):
        from uuid import uuid4

        from api.services.crawler import task_manager

        contexts = []
        for _ in range(4):
            context = MagicMock()
            db_session = MagicMock()
            db_session.commit = AsyncMock()
            context.__aenter__ = AsyncMock(return_value=db_session)
            context.__aexit__ = AsyncMock(return_value=None)
            contexts.append(context)

        async def crawl_batch(**kwargs):
            item = SimpleNamespace(
                status="success",
                url="https://huce.edu.vn/news/1",
                model_dump=lambda mode: {"status": "success", "url": "https://huce.edu.vn/news/1"},
                artifact_dir=None,
                not_modified=False,
                final_url="https://huce.edu.vn/news/1",
                etag=None,
                last_modified=None,
                content_hash=None,
                page_hash=None,
                http_status=200,
            )
            await kwargs["on_item_completed"](item, 1, 1)
            return SimpleNamespace(successful=1, total_urls=1)

        engine = MagicMock()
        engine.crawl_batch = AsyncMock(side_effect=crawl_batch)
        crawl_session_repository = MagicMock()
        crawl_session_repository.increment_progress = AsyncMock()
        crawl_session_repository.save_item_result = AsyncMock()
        crawl_session_repository.complete_session = AsyncMock()
        queue_repository = MagicMock()
        queue_repository.mark_crawled = AsyncMock()
        source_repository = MagicMock()
        source_repository.record_crawl_result = AsyncMock()
        crawled_url_repository = MagicMock()
        crawled_url_repository.get_conditional_headers_for_urls = AsyncMock(return_value={})

        with (
            patch.object(task_manager, "async_session_factory", side_effect=contexts.pop),
            patch.object(task_manager, "CrawlSessionRepository", return_value=crawl_session_repository),
            patch.object(task_manager, "CrawlQueueItemRepository", return_value=queue_repository),
            patch.object(task_manager, "CrawledUrlRepository", return_value=crawled_url_repository),
            patch.object(task_manager, "CrawlSourceRepository", return_value=source_repository),
            patch("api.services.crawler.core.engine.CrawlerCoreEngine", return_value=engine),
        ):
            await task_manager.run_background_crawl_session(
                session_id="source_20261205120000_abcd1234",
                urls=["https://huce.edu.vn/news/1"],
                session_uuid=uuid4(),
                crawl_source_id=uuid4(),
            )

        queue_repository.mark_crawled.assert_not_awaited()
        source_repository.record_crawl_result.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
