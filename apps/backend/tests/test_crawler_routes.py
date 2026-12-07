import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from api.constants.enums import UserRole
from api.core.dependencies import CurrentUser
from api.core.exceptions import ForbiddenException, UnauthorizedException
from api.schemas.crawler import StartQueueResponse
from api.services.crawler.service import CrawlerService
from api.services.crawler.task_manager import CrawlTaskManager
from api.v1.routes.crawler import get_crawl_media_file, router


class TestCrawlerRoutes(unittest.TestCase):
    def test_routes_registered_on_router(self):
        registered_routes = {}
        for r in router.routes:
            if hasattr(r, "path") and hasattr(r, "methods"):
                for m in r.methods:
                    registered_routes[(m, r.path)] = getattr(r, "status_code", None)

        # Verify POST /queue/start is HTTP 202
        self.assertIn(("POST", "/queue/start"), registered_routes)
        self.assertEqual(registered_routes[("POST", "/queue/start")], 202)

        # Verify POST /sessions/{session_id}/cancel is HTTP 200
        self.assertIn(("POST", "/sessions/{session_id}/cancel"), registered_routes)
        self.assertEqual(registered_routes[("POST", "/sessions/{session_id}/cancel")], 200)

        # Verify GET /sessions is HTTP 200
        self.assertIn(("GET", "/sessions"), registered_routes)
        self.assertEqual(registered_routes[("GET", "/sessions")], 200)

        # Verify GET /sessions/{session_id} is HTTP 200
        self.assertIn(("GET", "/sessions/{session_id}"), registered_routes)
        self.assertEqual(registered_routes[("GET", "/sessions/{session_id}")], 200)

        self.assertIn(("POST", "/sessions/{session_id}/resume"), registered_routes)
        self.assertEqual(registered_routes[("POST", "/sessions/{session_id}/resume")], 202)

        self.assertIn(("POST", "/sessions/{session_id}/ingest"), registered_routes)
        self.assertEqual(registered_routes[("POST", "/sessions/{session_id}/ingest")], 202)
        self.assertIn(("GET", "/sources"), registered_routes)
        self.assertIn(("POST", "/sources"), registered_routes)
        self.assertEqual(registered_routes[("POST", "/sources")], 201)
        self.assertIn(("PATCH", "/sources/{source_id}"), registered_routes)
        self.assertIn(("DELETE", "/sources/{source_id}"), registered_routes)
        self.assertIn(("GET", "/metrics"), registered_routes)

    def test_start_queue_response_schema(self):
        dto = StartQueueResponse(
            session_id="batch_20261123_120000",
            status="in_progress",
            total_urls=10,
        )
        data = dto.model_dump()
        self.assertEqual(data["session_id"], "batch_20261123_120000")
        self.assertEqual(data["status"], "in_progress")
        self.assertEqual(data["total_urls"], 10)
        self.assertIn("message", data)

    def test_task_manager_concurrency_guard(self):
        manager = CrawlTaskManager()
        mock_task = MagicMock()
        mock_task.done.return_value = False

        manager.register("sess_active", mock_task)
        self.assertEqual(manager.get_active_session_id(), "sess_active")
        self.assertTrue(manager.is_active("sess_active"))

        # Cancellation
        self.assertTrue(manager.cancel("sess_active"))
        mock_task.cancel.assert_called_once()


class TestCrawlerMediaRouteAuth(unittest.IsolatedAsyncioTestCase):
    async def test_media_route_requires_admin_or_valid_signature(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_dir = root / "pages" / "hash123" / "pdfs"
            pdf_dir.mkdir(parents=True)
            pdf_file = pdf_dir / "doc.pdf"
            pdf_file.write_bytes(b"%PDF-1.4 sample")

            admin_user = CurrentUser(
                id=uuid4(),
                username="admin",
                email="admin@huce.edu.vn",
                role=UserRole.ADMIN,
            )
            normal_user = CurrentUser(
                id=uuid4(),
                username="student",
                email="student@huce.edu.vn",
                role=UserRole.USER,
            )

            with patch("api.v1.routes.crawler.CrawlerService", return_value=CrawlerService(base_data_dir=root)) as mock_cls:
                mock_cls.verify_media_signature = CrawlerService.verify_media_signature

                # 1. Anonymous without signature -> 401 Unauthorized
                with self.assertRaises(UnauthorizedException):
                    await get_crawl_media_file("hash123", "pdfs", "doc.pdf", current_user=None, exp=None, sig=None)

                # 2. Non-admin user without signature -> 403 Forbidden
                with self.assertRaises(ForbiddenException):
                    await get_crawl_media_file("hash123", "pdfs", "doc.pdf", current_user=normal_user, exp=None, sig=None)

                # 3. Invalid/expired signature -> 403 Forbidden
                with self.assertRaises(ForbiddenException):
                    await get_crawl_media_file("hash123", "pdfs", "doc.pdf", current_user=None, exp=1, sig="bad")

                # 4. Valid signed URL without Bearer token -> 200 FileResponse
                signed_url = CrawlerService.sign_media_url("hash123", "pdfs", "doc.pdf")
                qs = parse_qs(urlsplit(signed_url).query)
                resp_signed = await get_crawl_media_file(
                    "hash123",
                    "pdfs",
                    "doc.pdf",
                    current_user=None,
                    exp=int(qs["exp"][0]),
                    sig=qs["sig"][0],
                )
                self.assertEqual(Path(resp_signed.path).resolve(), pdf_file.resolve())

                # 5. Admin user without signature -> 200 FileResponse
                resp_admin = await get_crawl_media_file(
                    "hash123",
                    "pdfs",
                    "doc.pdf",
                    current_user=admin_user,
                    exp=None,
                    sig=None,
                )
                self.assertEqual(Path(resp_admin.path).resolve(), pdf_file.resolve())


if __name__ == "__main__":
    unittest.main()
