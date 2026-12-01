import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from api.constants.enums import CrawlSessionStatus
from api.core.exceptions import BadRequestException, ConflictException, EntityNotFoundException
from api.schemas.crawler import StartQueueRequest
from api.services.crawler.service import CrawlerService


class TestCrawlerService(unittest.IsolatedAsyncioTestCase):
    """Focused unit tests for CrawlerService media safety, queue concurrency, and cancellation."""

    def test_resolve_media_file_validation_and_traversal_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            valid_dir = root / "pages" / "abc123" / "pdfs"
            valid_dir.mkdir(parents=True)
            valid_pdf = valid_dir / "quyche.pdf"
            valid_pdf.write_bytes(b"%PDF-1.4 test")

            outside_file = root / "secret.txt"
            outside_file.write_text("top-secret", encoding="utf-8")

            svc = CrawlerService(base_data_dir=root)

            # 1. Valid file inside root succeeds
            resolved_path, mime_type, safe_name = svc.resolve_media_file("abc123", "pdfs", "quyche.pdf")
            self.assertEqual(resolved_path, valid_pdf.resolve())
            self.assertEqual(mime_type, "application/pdf")
            self.assertEqual(safe_name, "quyche.pdf")

            # 2. Invalid media_type rejected
            with self.assertRaises(BadRequestException):
                svc.resolve_media_file("abc123", "scripts", "quyche.pdf")

            # 3. Path traversal & absolute path rejected (Path.name strips dirs -> file not found inside root)
            with self.assertRaises(EntityNotFoundException):
                svc.resolve_media_file("abc123", "pdfs", "../../secret.txt")
            with self.assertRaises(EntityNotFoundException):
                svc.resolve_media_file("abc123", "pdfs", str(outside_file))

            # 4. Symlink escaping media root rejected
            escape_link = valid_dir / "escape.pdf"
            try:
                os.symlink(outside_file, escape_link)
            except (OSError, NotImplementedError):
                pass
            else:
                with self.assertRaises(EntityNotFoundException):
                    svc.resolve_media_file("abc123", "pdfs", "escape.pdf")

    async def test_start_crawling_queue_conflict_and_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            queue_dir = root / "crawl-queue"
            queue_dir.mkdir(parents=True)
            (queue_dir / "approved.json").write_text('{"urls": ["https://huce.edu.vn/a"]}', encoding="utf-8")

            session_repo = AsyncMock()
            svc = CrawlerService(session_repo=session_repo, base_data_dir=root)
            payload = StartQueueRequest(max_concurrency=2, auto_ingest=False)

            # 1. Active session in DB -> raises ConflictException
            session_repo.get_active_session.return_value = MagicMock(session_id_str="batch_active")
            with patch("api.services.crawler.service.crawl_task_manager.get_active_session_id", return_value=None):
                with self.assertRaises(ConflictException):
                    await svc.start_crawling_queue(payload=payload, created_by_id=uuid4())

            # 2. No active session -> creates DB session and registers background task
            session_repo.get_active_session.return_value = None
            session_repo.create_session.return_value = MagicMock(id=uuid4())

            fake_qm = MagicMock()
            fake_qm.queue_dir = queue_dir
            fake_qm.load_approved_urls.return_value = ["https://huce.edu.vn/a", "https://huce.edu.vn/b"]

            fake_task = MagicMock()

            def _fake_create_task(coro):
                coro.close()
                return fake_task

            with (
                patch("api.services.crawler.service.crawl_task_manager.get_active_session_id", return_value=None),
                patch("api.services.crawler.service.crawl_task_manager.register") as mock_register,
                patch("api.services.crawler.service.ReviewQueueManager", return_value=fake_qm),
                patch("api.services.crawler.service.asyncio.create_task", side_effect=_fake_create_task),
            ):
                res = await svc.start_crawling_queue(payload=payload, created_by_id=uuid4())

            self.assertEqual(res.status, "in_progress")
            self.assertEqual(res.total_urls, 2)
            session_repo.create_session.assert_awaited_once()
            mock_register.assert_called_once_with(res.session_id, fake_task)

    async def test_cancel_session_updates_pending_db_session_and_handles_unknown(self):
        session_repo = AsyncMock()
        svc = CrawlerService(session_repo=session_repo)

        # 1. Pending DB session not in memory -> marked CANCELLED in DB
        pending_session = MagicMock(
            session_id_str="batch_pending",
            status=CrawlSessionStatus.PENDING,
            duration_seconds=1.5,
        )
        session_repo.get_by_session_id_str.return_value = pending_session
        with patch("api.services.crawler.service.crawl_task_manager.cancel", return_value=False):
            code, _, data = await svc.cancel_session("batch_pending")

        self.assertEqual(code, "SESSION_CANCELLED")
        self.assertEqual(data["status"], "cancelled")
        session_repo.complete_session.assert_awaited_once()
        call_kwargs = session_repo.complete_session.await_args.kwargs
        self.assertEqual(call_kwargs["status"], CrawlSessionStatus.CANCELLED)

        # 2. Unknown session ID -> returns SESSION_NOT_ACTIVE with status 'unknown'
        session_repo.get_by_session_id_str.return_value = None
        with patch("api.services.crawler.service.crawl_task_manager.cancel", return_value=False):
            code_u, _, data_u = await svc.cancel_session("nonexistent_session")

        self.assertEqual(code_u, "SESSION_NOT_ACTIVE")
        self.assertEqual(data_u["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
