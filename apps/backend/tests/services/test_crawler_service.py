import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from sqlalchemy.exc import IntegrityError

from api.constants.enums import CrawlSessionStatus
from api.core.exceptions import (
    BadRequestException,
    ConflictException,
    EntityNotFoundException,
)
from api.schemas.crawler import (
    ApproveQueueRequest,
    CrawlDirectRequest,
    IngestSessionRequest,
    SelectedCrawlMedia,
    StartQueueRequest,
)
from api.services.crawler.discovery.schemas import DiscoveredItem, DiscoveryResult
from api.services.crawler.ingestion.schemas import IngestItemResult
from api.services.crawler.schemas import CrawlResult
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

    def test_artifact_ingestion_state_requires_a_saved_document(self):
        with tempfile.TemporaryDirectory() as tmp:
            page_dir = Path(tmp) / "pages" / "page_hash"
            page_dir.mkdir(parents=True)
            ingestion_file = page_dir / "ingestion.json"
            service = CrawlerService(base_data_dir=Path(tmp))

            ingestion_file.write_text(
                json.dumps({
                    "ingested_at": "2026-12-07T00:00:00Z",
                    "documents": [{"status": "skipped", "document_id": None}],
                }),
                encoding="utf-8",
            )
            skipped_result = service.enrich_item_with_artifacts("page_hash", Path(tmp))
            self.assertFalse(skipped_result["is_ingested"])

            ingestion_file.write_text(
                json.dumps({
                    "ingested_at": "2026-12-07T00:00:00Z",
                    "documents": [{"status": "uploaded", "document_id": "doc-id"}],
                }),
                encoding="utf-8",
            )
            uploaded_result = service.enrich_item_with_artifacts("page_hash", Path(tmp))
            self.assertTrue(uploaded_result["is_ingested"])

    async def test_ingest_page_forwards_selected_media_to_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            page_dir = Path(tmp) / "pages" / "page_hash"
            page_dir.mkdir(parents=True)
            adapter = AsyncMock()
            service = CrawlerService(adapter=adapter, base_data_dir=Path(tmp))
            payload = IngestSessionRequest(
                page_hash="page_hash",
                selected_media=[
                    SelectedCrawlMedia(kind="image", file_name="scan.jpg"),
                ],
            )

            await service.ingest_artifacts(payload, uuid4())

            adapter.ingest_page.assert_awaited_once()
            self.assertEqual(
                adapter.ingest_page.await_args.kwargs["selected_media"],
                {("image", "scan.jpg")},
            )

    async def test_media_selection_is_rejected_for_whole_session_ingestion(self):
        adapter = AsyncMock()
        service = CrawlerService(adapter=adapter)
        payload = IngestSessionRequest(
            session_id="session",
            selected_media=[SelectedCrawlMedia(kind="image", file_name="scan.jpg")],
        )

        with self.assertRaises(BadRequestException):
            await service.ingest_artifacts(payload, uuid4())
        adapter.ingest_session.assert_not_awaited()

    async def test_direct_crawl_does_not_report_skipped_content_as_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            page_dir = Path(tmp) / "pages" / "page_hash"
            page_dir.mkdir(parents=True)
            markdown_path = page_dir / "content.md"
            markdown_path.write_text("# A short page", encoding="utf-8")

            crawl_result = MagicMock()
            crawl_result.url = "https://huce.edu.vn/news"
            crawl_result.status = "success"
            crawl_result.title = "A short page"
            crawl_result.page_hash = "page_hash"
            crawl_result.artifact_dir = page_dir
            crawl_result.markdown_path = markdown_path
            crawl_result.errors = []
            crawl_result.not_modified = False
            crawl_result.final_url = crawl_result.url
            crawl_result.content_hash = "content-hash"
            crawl_result.http_status = 200
            crawl_result.pdf_count = 0
            crawl_result.image_count = 0

            engine = MagicMock()
            engine.crawl_url = AsyncMock(return_value=crawl_result)
            adapter = MagicMock()
            adapter.ingest_page = AsyncMock()
            service = CrawlerService(adapter=adapter, base_data_dir=Path(tmp))
            payload = CrawlDirectRequest(url=crawl_result.url, auto_ingest=True)

            with patch("api.services.crawler.service.CrawlerCoreEngine", return_value=engine):
                adapter.ingest_page.return_value = [
                    IngestItemResult(
                        title="A short page",
                        file_name="page_content.md",
                        file_type="md",
                        source_url=crawl_result.url,
                        status="skipped",
                        error="No meaningful content.",
                    )
                ]
                skipped_response = await service.crawl_direct_url(payload, uuid4())
                self.assertFalse(skipped_response["ingested"])

                adapter.ingest_page.return_value = [
                    IngestItemResult(
                        title="A short page",
                        file_name="page_content.md",
                        file_type="md",
                        source_url=crawl_result.url,
                        status="uploaded",
                        document_id=uuid4(),
                    )
                ]
                uploaded_response = await service.crawl_direct_url(payload, uuid4())
                self.assertTrue(uploaded_response["ingested"])

    async def test_start_crawling_queue_conflict_and_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            queue_dir = root / "crawl-queue"
            queue_dir.mkdir(parents=True)
            (queue_dir / "approved.json").write_text('{"urls": ["https://huce.edu.vn/a"]}', encoding="utf-8")

            session_repo = AsyncMock()
            queue_repo = AsyncMock()
            queue_repo.has_items.return_value = True
            queue_repo.get_approved_urls.return_value = [
                "https://huce.edu.vn/a",
                "https://huce.edu.vn/b",
            ]
            svc = CrawlerService(session_repo=session_repo, queue_repo=queue_repo, base_data_dir=root)
            payload = StartQueueRequest(max_concurrency=2, auto_ingest=False)

            # 1. Active session in DB -> raises ConflictException
            session_repo.get_active_session.return_value = MagicMock(session_id_str="batch_active")
            with (
                patch("api.services.crawler.service.crawl_task_manager.get_active_session_id", return_value=None),
                self.assertRaises(ConflictException),
            ):
                await svc.start_crawling_queue(payload=payload, created_by_id=uuid4())

            # 2. No active session -> creates DB session and registers background task
            session_repo.get_active_session.return_value = None
            session_repo.create_session.return_value = MagicMock(id=uuid4())

            fake_task = MagicMock()

            def _fake_create_task(coro):
                coro.close()
                return fake_task

            with (
                patch("api.services.crawler.service.crawl_task_manager.get_active_session_id", return_value=None),
                patch("api.services.crawler.service.crawl_task_manager.register") as mock_register,
                patch("api.services.crawler.service.asyncio.create_task", side_effect=_fake_create_task),
            ):
                res = await svc.start_crawling_queue(payload=payload, created_by_id=uuid4())

            self.assertEqual(res.status, "in_progress")
            self.assertEqual(res.total_urls, 2)
            session_repo.create_session.assert_awaited_once()
            mock_register.assert_called_once_with(res.session_id, fake_task)

    async def test_start_crawling_queue_translates_database_active_session_race(self):
        session_repo = AsyncMock()
        session_repo.get_active_session.return_value = None
        session_repo.create_session.side_effect = IntegrityError("insert", {}, RuntimeError("unique index"))
        queue_repo = AsyncMock()
        queue_repo.has_items.return_value = True
        queue_repo.get_approved_urls.return_value = ["https://huce.edu.vn/a"]
        service = CrawlerService(session_repo=session_repo, queue_repo=queue_repo)

        with (
            patch("api.services.crawler.service.crawl_task_manager.get_active_session_id", return_value=None),
            self.assertRaises(ConflictException),
        ):
            await service.start_crawling_queue(
                payload=StartQueueRequest(auto_ingest=False),
                created_by_id=uuid4(),
            )

        session_repo.create_session.assert_awaited_once()

    async def test_resume_crawling_session_retries_failed_and_unfinished_urls_only(self):
        session_repo = AsyncMock()
        session_repo.get_active_session.return_value = None
        previous = MagicMock(
            id=uuid4(),
            session_id_str="batch_interrupted",
            status=CrawlSessionStatus.INTERRUPTED,
            source_domain="huce.edu.vn",
            crawl_options={
                "urls": [
                    "https://huce.edu.vn/success",
                    "https://huce.edu.vn/failed",
                    "https://huce.edu.vn/not-started",
                ],
                "max_concurrency": 3,
                "auto_ingest": True,
                "auto_publish": False,
                "category_id": None,
                "clear_queue": True,
            },
            items=[
                MagicMock(url="https://huce.edu.vn/success", status=2),
                MagicMock(url="https://huce.edu.vn/failed", status=4),
            ],
        )
        session_repo.get_by_session_id_str.return_value = previous
        new_session = MagicMock(id=uuid4())
        session_repo.create_session.return_value = new_session
        service = CrawlerService(session_repo=session_repo)
        fake_task = MagicMock()

        def fake_create_task(coro):
            coro.close()
            return fake_task

        with (
            patch("api.services.crawler.service.crawl_task_manager.get_active_session_id", return_value=None),
            patch("api.services.crawler.service.crawl_task_manager.register") as register,
            patch("api.services.crawler.service.asyncio.create_task", side_effect=fake_create_task),
        ):
            result = await service.resume_crawling_session(
                session_id="batch_interrupted",
                created_by_id=uuid4(),
            )

        self.assertEqual(result.total_urls, 2)
        self.assertTrue(result.session_id.startswith("resume_"))
        create_kwargs = session_repo.create_session.await_args.kwargs
        self.assertEqual(
            create_kwargs["crawl_options"]["urls"],
            ["https://huce.edu.vn/failed", "https://huce.edu.vn/not-started"],
        )
        self.assertFalse(create_kwargs["crawl_options"]["clear_queue"])
        self.assertEqual(create_kwargs["resumed_from_id"], previous.id)
        register.assert_called_once_with(result.session_id, fake_task)

    async def test_resume_scheduled_session_preserves_crawl_source_id(self):
        source_id = uuid4()
        session_repo = AsyncMock()
        session_repo.get_active_session.return_value = None
        previous = MagicMock(
            id=uuid4(),
            session_id_str="source_20261205120000_abcd1234",
            status=CrawlSessionStatus.INTERRUPTED,
            source_domain="huce.edu.vn",
            crawl_source_id=source_id,
            crawl_options={
                "urls": ["https://huce.edu.vn/a", "https://huce.edu.vn/b"],
                "max_concurrency": None,
                "clear_queue": False,
            },
            items=[MagicMock(url="https://huce.edu.vn/a", status=2)],
        )
        session_repo.get_by_session_id_str.return_value = previous
        session_repo.create_session.return_value = MagicMock(id=uuid4())
        service = CrawlerService(session_repo=session_repo)

        with (
            patch("api.services.crawler.service.crawl_task_manager.get_active_session_id", return_value=None),
            patch.object(service, "_launch_background_crawl") as launch_mock,
        ):
            result = await service.resume_crawling_session(
                session_id="source_20261205120000_abcd1234",
                created_by_id=uuid4(),
            )

        self.assertEqual(result.total_urls, 1)
        self.assertEqual(session_repo.create_session.await_args.kwargs["crawl_source_id"], source_id)
        self.assertEqual(launch_mock.call_args.kwargs["crawl_source_id"], source_id)
        self.assertEqual(launch_mock.call_args.kwargs["max_concurrency"], 2)

    async def test_scheduled_crawl_tolerates_child_discovery_failures_at_depth_ge_2(self):
        import httpx

        from api.services.crawler.discovery.url_normalizer import UrlNormalizer
        from api.services.crawler.exceptions import CrawlerException

        class PartialFailureDiscovery:
            def __init__(self) -> None:
                self.normalizer = UrlNormalizer(allowed_domains=["huce.edu.vn"])
                self.closed = False

            async def discover(self, url: str, max_items: int):
                if url == "https://huce.edu.vn/":
                    return DiscoveryResult(
                        source_url=url,
                        total_discovered=2,
                        items=[
                            DiscoveredItem(url="https://huce.edu.vn/broken", title="Broken"),
                            DiscoveredItem(url="https://huce.edu.vn/ok", title="OK"),
                        ],
                    )
                if url == "https://huce.edu.vn/broken":
                    raise CrawlerException("Child page failed")
                return DiscoveryResult(
                    source_url=url,
                    total_discovered=1,
                    items=[DiscoveredItem(url="https://huce.edu.vn/ok/leaf", title="Leaf")],
                )

            async def aclose(self) -> None:
                self.closed = True

        session_repo = AsyncMock()
        session_repo.get_active_session.return_value = None
        session_repo.session = MagicMock(commit=AsyncMock())
        session_repo.create_session.return_value = MagicMock(id=uuid4())
        service = CrawlerService(session_repo=session_repo)
        discovery = PartialFailureDiscovery()

        with (
            patch("api.services.crawler.service.crawl_task_manager.get_active_session_id", return_value=None),
            patch("api.services.crawler.service.DiscoveryEngine", return_value=discovery),
            patch.object(service, "_launch_background_crawl"),
        ):
            result = await service.start_scheduled_crawl(
                source_id=uuid4(),
                source_url="https://huce.edu.vn/",
                crawl_depth=2,
            )

        self.assertIsNotNone(result)
        self.assertEqual(result.total_urls, 3)
        self.assertTrue(discovery.closed)

        class RootFailureDiscovery(PartialFailureDiscovery):
            async def discover(self, url: str, max_items: int):
                raise httpx.ConnectError("Root unreachable")

        with (
            patch("api.services.crawler.service.crawl_task_manager.get_active_session_id", return_value=None),
            patch("api.services.crawler.service.DiscoveryEngine", return_value=RootFailureDiscovery()),
            self.assertRaises(httpx.ConnectError),
        ):
            await service.start_scheduled_crawl(
                source_id=uuid4(),
                source_url="https://huce.edu.vn/",
                crawl_depth=2,
            )

    async def test_resume_rejects_sessions_without_saved_request_urls(self):
        session_repo = AsyncMock()
        session_repo.get_active_session.return_value = None
        session_repo.get_by_session_id_str.return_value = MagicMock(
            status=CrawlSessionStatus.INTERRUPTED,
            crawl_options={},
            items=[],
        )
        service = CrawlerService(session_repo=session_repo)

        with (
            patch("api.services.crawler.service.crawl_task_manager.get_active_session_id", return_value=None),
            self.assertRaises(ConflictException),
        ):
            await service.resume_crawling_session(
                session_id="legacy_session",
                created_by_id=uuid4(),
            )

    async def test_background_session_ingestion_requires_artifacts_and_schedules_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            session_dir = Path(tmp) / "sessions" / "batch_done"
            session_dir.mkdir(parents=True)
            session_repo = AsyncMock()
            session_repo.get_by_session_id_str.return_value = MagicMock(
                status=CrawlSessionStatus.COMPLETED
            )
            service = CrawlerService(session_repo=session_repo, base_data_dir=Path(tmp))
            user_id = uuid4()

            with patch(
                "api.services.crawler.service.start_background_ingestion",
                new_callable=AsyncMock,
                return_value=True,
            ) as start_task:
                response = await service.start_background_session_ingestion(
                    session_id="batch_done",
                    category_id=None,
                    auto_publish=True,
                    created_by_id=user_id,
                )

            self.assertEqual(response["ingestion_status"], "in_progress")
            start_task.assert_awaited_once_with(
                session_id="batch_done",
                category_id=None,
                auto_publish=True,
                created_by_id=user_id,
            )

    async def test_legacy_session_details_keep_synchronous_ingest_compatibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            session_dir = Path(tmp) / "sessions" / "legacy_session"
            session_dir.mkdir(parents=True)
            (session_dir / "session.json").write_text(
                '{"session_id":"legacy_session","status":"completed"}',
                encoding="utf-8",
            )
            service = CrawlerService(base_data_dir=Path(tmp))

            _, data = await service.get_session_details("legacy_session")

            self.assertFalse(data["session"]["background_ingest_supported"])

    async def test_get_queue_imports_legacy_json_queue_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            queue_dir = root / "crawl-queue"
            queue_dir.mkdir()
            discovered = DiscoveryResult(
                source_url="https://huce.edu.vn/news",
                total_discovered=1,
                items=[DiscoveredItem(url="https://huce.edu.vn/a", title="A")],
            )
            (queue_dir / "discovered_legacy.json").write_text(
                discovered.model_dump_json(),
                encoding="utf-8",
            )
            (queue_dir / "approved.json").write_text(
                '{"urls":["https://huce.edu.vn/a"]}',
                encoding="utf-8",
            )

            queue_repo = AsyncMock()
            queue_repo.has_items.return_value = False
            queue_repo.get_batch_summaries.return_value = []
            queue_repo.get_approved_urls.return_value = ["https://huce.edu.vn/a"]
            service = CrawlerService(queue_repo=queue_repo, base_data_dir=root)

            response = await service.get_queue()

            queue_repo.save_discovered_batch.assert_awaited_once()
            queue_repo.save_legacy_approved_urls.assert_awaited_once_with(["https://huce.edu.vn/a"])
            queue_repo.approve_urls.assert_awaited_once_with(["https://huce.edu.vn/a"])
            self.assertEqual(response["approved_urls"], ["https://huce.edu.vn/a"])

    async def test_db_queue_operations_preserve_existing_response_shapes(self):
        queue_repo = AsyncMock()
        queue_repo.has_items.return_value = True
        queue_repo.get_batch_summaries.return_value = [
            {"filename": "discovered_1.json", "source_url": "https://huce.edu.vn", "total": 1, "created_at": 1.0}
        ]
        queue_repo.get_approved_urls.return_value = ["https://huce.edu.vn/a"]
        queue_repo.approve_items.return_value = ["https://huce.edu.vn/a"]
        queue_repo.remove_approved_url.return_value = []
        service = CrawlerService(queue_repo=queue_repo)

        queue = await service.get_queue()
        approved = await service.approve_queue_urls(
            payload=ApproveQueueRequest(
                queue_file="discovered_1.json",
                approved_urls=["https://huce.edu.vn/a"],
            )
        )
        removed = await service.remove_queue_item("https://huce.edu.vn/a")
        cleared = await service.clear_queue()

        self.assertEqual(queue["approved_total"], 1)
        self.assertEqual(queue["discovered_files"][0]["filename"], "discovered_1.json")
        self.assertEqual(approved["approved_file"], "approved.json")
        self.assertEqual(approved["total_approved"], 1)
        self.assertEqual(removed, {"approved_total": 0, "approved_urls": []})
        self.assertEqual(cleared, {"approved_total": 0, "approved_urls": []})
        queue_repo.clear_approved_items.assert_awaited_once()

    async def test_direct_crawl_ingests_cached_artifacts_after_304(self):
        url = "https://huce.edu.vn/news"
        artifact_dir = Path("crawl-artifacts") / "page-hash"
        result = CrawlResult(
            url=url,
            status="success",
            title="Cached page",
            page_hash="page-hash",
            artifact_dir=artifact_dir,
            final_url=url,
            content_hash="sha256:cached",
            etag='"v1"',
            http_status=304,
            not_modified=True,
        )
        crawled_url_repo = AsyncMock()
        crawled_url_repo.get_conditional_headers.return_value = {"etag": '"v1"'}
        adapter = AsyncMock()
        service = CrawlerService(
            crawled_url_repo=crawled_url_repo,
            adapter=adapter,
        )

        with patch("api.services.crawler.service.CrawlerCoreEngine") as engine_class:
            engine_class.return_value.crawl_url = AsyncMock(return_value=result)
            response = await service.crawl_direct_url(
                CrawlDirectRequest(url=url, auto_ingest=True),
                created_by_id=uuid4(),
            )

        engine_class.return_value.crawl_url.assert_awaited_once_with(
            url,
            conditional_headers={"etag": '"v1"'},
        )
        crawled_url_repo.session.commit.assert_awaited_once()
        crawled_url_repo.record_not_modified.assert_awaited_once()
        adapter.ingest_page.assert_awaited_once_with(
            page_dir=artifact_dir,
            category_id=None,
            auto_publish=False,
            created_by_id=unittest.mock.ANY,
        )
        self.assertTrue(response["not_modified"])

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

    def test_media_url_signing_and_verification(self):
        signed_url = CrawlerService.sign_media_url(
            "abc123",
            "pdfs",
            "quyche.pdf",
            expires_at=2_000_000_000,
        )
        self.assertIn("/api/v1/crawler/media/abc123/pdfs/quyche.pdf?", signed_url)
        from urllib.parse import parse_qs, urlsplit

        qs = parse_qs(urlsplit(signed_url).query)
        exp = int(qs["exp"][0])
        sig = qs["sig"][0]

        self.assertTrue(
            CrawlerService.verify_media_signature("abc123", "pdfs", "quyche.pdf", exp=exp, sig=sig, now=1_999_999_000)
        )
        # Expired signature rejected
        self.assertFalse(
            CrawlerService.verify_media_signature("abc123", "pdfs", "quyche.pdf", exp=exp, sig=sig, now=2_000_000_001)
        )
        # Tampered filename rejected
        self.assertFalse(
            CrawlerService.verify_media_signature("abc123", "pdfs", "other.pdf", exp=exp, sig=sig, now=1_999_999_000)
        )
        # Tampered signature rejected
        self.assertFalse(
            CrawlerService.verify_media_signature("abc123", "pdfs", "quyche.pdf", exp=exp, sig="0" * 64, now=1_999_999_000)
        )

    async def test_engine_passes_configured_max_size_mb_to_file_downloader(self):
        from api.core.config import settings
        from api.services.crawler.core.engine import CrawlerCoreEngine

        with tempfile.TemporaryDirectory() as tmp:
            engine = CrawlerCoreEngine(base_data_dir=Path(tmp), check_dns=False)
            fake_link = MagicMock(url="https://huce.edu.vn/a.pdf", title="a.pdf")
            fake_res = MagicMock(
                file_name="a.pdf",
                file_size=123,
                file_hash="sha256:abc",
                mime_type="application/pdf",
            )
            with patch(
                "api.services.crawler.core.engine.FileDownloader.download_file_stream",
                new_callable=AsyncMock,
                return_value=fake_res,
            ) as mock_dl:
                await engine._download_media_batch(
                    client=MagicMock(),
                    links=[fake_link],
                    dest_dir=Path(tmp) / "pdfs",
                    media_type="pdf",
                    media_mapping={},
                    errors=[],
                    include_preferred_name=True,
                )

            mock_dl.assert_awaited_once()
            self.assertEqual(mock_dl.await_args.kwargs["max_size_mb"], settings.CRAWLER_MAX_FILE_SIZE_MB)


if __name__ == "__main__":
    unittest.main()
