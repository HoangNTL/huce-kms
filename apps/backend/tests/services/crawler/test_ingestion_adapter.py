import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

from api.core.exceptions import BadRequestException
from api.models.document import Document
from api.schemas.document import DocumentResponse
from api.services.crawler.ingestion.adapter import CrawlIngestionAdapter


class TestIngestionAdapter(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base_dir = Path(self.temp_dir.name)

        # Setup dummy page
        self.page_dir = self.base_dir / "page_abc"
        (self.page_dir / "pdfs").mkdir(parents=True, exist_ok=True)

        meta_data = {
            "schema_version": "1.0",
            "source": {
                "url": "https://ctsv.huce.edu.vn/tb-1",
                "canonical_url": "https://ctsv.huce.edu.vn/tb-1",
                "domain": "ctsv.huce.edu.vn",
                "type": "web",
            },
            "content": {
                "title": "Thông báo học bổng",
                "published_at": "11/11/2026",
                "crawled_at": "2026-11-11T00:00:00Z",
                "markdown_file": "content.md",
                "content_hash": "abc123hash",
            },
            "media": {"pdfs": [], "images": []},
            "crawl": {"status": "success", "http_status": 200},
        }
        (self.page_dir / "metadata.json").write_text(json.dumps(meta_data), encoding="utf-8")
        (self.page_dir / "content.md").write_text(
            "# Thông báo học bổng\n\nNội dung chi tiết về chương trình học bổng khuyến khích học tập kỳ 1 năm học 2026-2027 dành cho sinh viên xuất sắc.",
            encoding="utf-8",
        )
        (self.page_dir / "pdfs" / "quyet_dinh.pdf").write_bytes(b"%PDF-1.4 dummy content")

        # Mock dependencies
        self.mock_doc_service = MagicMock()
        self.mock_doc_service.storage_service = MagicMock()
        self.mock_doc_service.storage_service.upload_file = AsyncMock(return_value="documents/mock.pdf")
        self.mock_doc_repo = MagicMock()
        self.mock_doc_repo.get_by_file_hash = AsyncMock(return_value=None)
        self.mock_doc_repo.get_by_source_url = AsyncMock(return_value=[])
        self.mock_doc_repo.session = MagicMock()
        self.mock_doc_repo.session.execute = AsyncMock()
        self.mock_doc_repo.session.commit = AsyncMock()
        self.mock_doc_repo.session.rollback = AsyncMock()

        # When creating in draft mode
        async def fake_create(doc):
            doc.id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef0")
            return doc

        self.mock_doc_repo.create = AsyncMock(side_effect=fake_create)

        self.adapter = CrawlIngestionAdapter(
            document_service=self.mock_doc_service,
            document_repo=self.mock_doc_repo,
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    async def test_ingest_page_draft_mode(self):
        results = await self.adapter.ingest_page(self.page_dir, auto_publish=False)
        self.assertEqual(len(results), 2)  # 1 markdown + 1 pdf
        self.assertEqual(results[0].status, "uploaded")
        self.assertEqual(results[0].file_type, "md")
        self.assertEqual(results[1].status, "uploaded")
        self.assertEqual(results[1].file_type, "pdf")
        self.assertEqual(self.mock_doc_repo.create.call_count, 2)
        self.mock_doc_service.upload_and_process_document.assert_not_called()

    async def test_ingest_page_auto_publish_mode(self):
        now = datetime.now(timezone.utc)
        mock_resp = DocumentResponse(
            id=UUID("018e3a2b-7c10-7b56-8a5e-851944621ef1"),
            title="Thông báo học bổng",
            file_name="page_abc_content.md",
            file_path="/data/uploads/page_abc_content.md",
            file_type="md",
            file_size=100,
            file_hash="hash123",
            status="indexed",
            created_by_id=None,
            total_pages=1,
            chunk_count=3,
            error_message=None,
            created_at=now,
            updated_at=now,
        )
        self.mock_doc_service.upload_and_process_document = AsyncMock(return_value=mock_resp)

        results = await self.adapter.ingest_page(self.page_dir, auto_publish=True)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].status, "indexed")
        self.assertEqual(results[0].chunks_count, 3)
        self.assertEqual(self.mock_doc_service.upload_and_process_document.call_count, 2)

    async def test_ingest_duplicate_skips(self):
        # Mock that file_hash already exists
        existing_doc = MagicMock()
        existing_doc.id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef2")
        self.mock_doc_repo.get_by_file_hash = AsyncMock(return_value=existing_doc)

        results = await self.adapter.ingest_page(self.page_dir, auto_publish=False)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].status, "skipped")
        self.assertEqual(results[1].status, "skipped")
        self.mock_doc_repo.create.assert_not_called()

    async def test_ingest_session(self):
        session_dir = self.base_dir / "sessions" / "sess_xyz"
        session_dir.mkdir(parents=True, exist_ok=True)
        results_data = [
            {"artifact_dir": str(self.page_dir), "status": "success", "url": "https://ctsv.huce.edu.vn/tb-1"}
        ]
        (session_dir / "results.json").write_text(json.dumps(results_data), encoding="utf-8")

        summary = await self.adapter.ingest_session(session_dir, auto_publish=False)
        self.assertEqual(summary.total_pages, 1)
        self.assertEqual(summary.total_documents, 2)
        self.assertEqual(summary.successful, 2)
        self.assertEqual(summary.failed, 0)

    async def test_stub_markdown_is_skipped(self):
        # Overwrite content.md with pure stub wrapper containing only header, view count, and Drive link
        stub_md = (
            "# Quy định Tổ chức và Đánh giá Thực tập tốt nghiệp Trường Đại học Xây dựng Hà Nội\n\n"
            "- **Nguồn:** https://sinhvien.huce.edu.vn/tin-tuc/quy-dinh.html\n"
            "- **Ngày crawl:** 2026-11-18T14:09:06Z\n\n"
            "---\n\n"
            "##### Quy định Tổ chức và Đánh giá Thực tập tốt nghiệp Trường Đại học Xây dựng Hà Nội\n\n"
            "26/01/2026 - Lượt xem: 5370\n\n"
            "[Tài liệu đính kèm (Google Drive)](https://drive.google.com/uc?export=download&id=1bp-q_dnLETKyXJGHRBT9C4TQm8Gud5KV)\n"
        )
        (self.page_dir / "content.md").write_text(stub_md, encoding="utf-8")

        results = await self.adapter.ingest_page(self.page_dir, auto_publish=False)
        self.assertEqual(len(results), 2)
        # Markdown must be skipped because it is a stub
        self.assertEqual(results[0].status, "skipped")
        self.assertEqual(results[0].file_type, "md")
        self.assertIn("vỏ bọc", results[0].error or "")
        # Attached PDF must still be uploaded
        self.assertEqual(results[1].status, "uploaded")
        self.assertEqual(results[1].file_type, "pdf")

    async def test_selected_media_excludes_unselected_pdf_and_saves_selected_image(self):
        images_dir = self.page_dir / "images"
        images_dir.mkdir(parents=True, exist_ok=True)
        (images_dir / "event-photo.jpg").write_bytes(b"image-bytes" * 2048)

        with (
            patch.object(CrawlIngestionAdapter, "_has_ocr_provider", return_value=False),
            patch.object(CrawlIngestionAdapter, "is_scanned_document_image", return_value=False),
        ):
            results = await self.adapter.ingest_page(
                self.page_dir,
                auto_publish=False,
                selected_media={("image", "event-photo.jpg")},
            )

        self.assertEqual([item.file_type for item in results], ["md"])
        self.assertEqual(self.mock_doc_service.storage_service.upload_file.await_count, 2)
        ingestion_data = json.loads((self.page_dir / "ingestion.json").read_text(encoding="utf-8"))
        self.assertEqual(
            ingestion_data["selected_media"],
            [{"kind": "image", "file_name": "event-photo.jpg"}],
        )
        self.assertEqual(len(ingestion_data["assets"]), 1)

    async def test_empty_media_selection_skips_all_attachments_and_images(self):
        images_dir = self.page_dir / "images"
        images_dir.mkdir(parents=True, exist_ok=True)
        (images_dir / "event-photo.jpg").write_bytes(b"image-bytes" * 2048)
        (self.page_dir / "content.md").write_text(
            (self.page_dir / "content.md").read_text(encoding="utf-8")
            + "\n\n![Ảnh minh họa](./images/event-photo.jpg)\n",
            encoding="utf-8",
        )

        with patch.object(CrawlIngestionAdapter, "_has_ocr_provider", return_value=False):
            results = await self.adapter.ingest_page(
                self.page_dir,
                auto_publish=False,
                selected_media=set(),
            )

        self.assertEqual([item.file_type for item in results], ["md"])
        self.mock_doc_service.storage_service.upload_file.assert_awaited_once()
        ingestion_data = json.loads((self.page_dir / "ingestion.json").read_text(encoding="utf-8"))
        self.assertEqual(ingestion_data["selected_media"], [])
        self.assertEqual(ingestion_data["assets"], [])
        stored_markdown = self.mock_doc_service.storage_service.upload_file.await_args.kwargs[
            "file_bytes"
        ].decode("utf-8")
        self.assertNotIn("event-photo.jpg", stored_markdown)

    async def test_selected_media_must_exist_in_crawled_page(self):
        with self.assertRaises(BadRequestException):
            await self.adapter.ingest_page(
                self.page_dir,
                selected_media={("image", "not-downloaded.jpg")},
            )

    def test_is_meaningful_markdown_helper(self):
        stub = (
            "# Tiêu đề\n- **Nguồn:** https://abc.com\n- **Ngày crawl:** 2026-11-18\n---\n"
            "##### Tiêu đề lặp lại\n26/01/2026 - Lượt xem: 1200\n[Tải file](https://drive.google.com/xyz)"
        )
        self.assertFalse(CrawlIngestionAdapter.is_meaningful_markdown(stub))

        substantive = (
            "# Quy chế tuyển sinh\n- **Nguồn:** https://huce.edu.vn\n---\n"
            "Điều 1. Phạm vi điều chỉnh và đối tượng áp dụng.\n"
            "Quy chế này quy định về công tác tuyển sinh trình độ đại học chính quy của Trường Đại học Xây dựng Hà Nội."
        )
        self.assertTrue(CrawlIngestionAdapter.is_meaningful_markdown(substantive))

        ocr_enriched = (
            stub + "\n\n---\n\n## Nội dung trích xuất từ văn bản đính kèm (Ảnh scan)\n\n"
            "QUYẾT ĐỊNH Về việc ban hành quy định đánh giá kết quả học tập..."
        )
        self.assertTrue(CrawlIngestionAdapter.is_meaningful_markdown(ocr_enriched))

    async def test_ingest_session_deduplicates_mirrored_markdown_across_urls(self):
        mirror_dir = self.base_dir / "page_mirror"
        mirror_dir.mkdir(parents=True, exist_ok=True)
        mirror_meta = {
            "schema_version": "1.0",
            "source": {
                "url": "https://daotao.huce.edu.vn/tb-1-mirror",
                "canonical_url": "https://daotao.huce.edu.vn/tb-1-mirror",
                "domain": "daotao.huce.edu.vn",
                "type": "web",
            },
            "content": {
                "title": "Thông báo học bổng",
                "published_at": "11/11/2026",
                "crawled_at": "2026-11-12T00:00:00Z",
                "markdown_file": "content.md",
                "content_hash": "mirrorhash",
            },
            "media": {"pdfs": [], "images": []},
            "crawl": {"status": "success", "http_status": 200},
        }
        (mirror_dir / "metadata.json").write_text(json.dumps(mirror_meta), encoding="utf-8")
        (self.page_dir / "content.md").write_text(
            "# Thông báo học bổng\n- **Nguồn:** https://ctsv.huce.edu.vn/tb-1\n- **Ngày crawl:** 2026-11-11\n---\n"
            "Nội dung chi tiết về chương trình học bổng khuyến khích học tập kỳ 1 năm học 2026-2027.",
            encoding="utf-8",
        )
        (mirror_dir / "content.md").write_text(
            "# Thông báo học bổng\n- **Nguồn:** https://daotao.huce.edu.vn/tb-1-mirror\n- **Ngày crawl:** 2026-11-12\n---\n"
            "Nội dung chi tiết về chương trình học bổng khuyến khích học tập kỳ 1 năm học 2026-2027.",
            encoding="utf-8",
        )

        session_dir = self.base_dir / "sessions" / "sess_mirror"
        session_dir.mkdir(parents=True, exist_ok=True)
        (session_dir / "results.json").write_text(
            json.dumps([
                {"artifact_dir": str(self.page_dir), "status": "success", "url": "https://ctsv.huce.edu.vn/tb-1"},
                {"artifact_dir": str(mirror_dir), "status": "success", "url": "https://daotao.huce.edu.vn/tb-1-mirror"},
            ]),
            encoding="utf-8",
        )

        summary = await self.adapter.ingest_session(session_dir, auto_publish=False)
        md_items = [it for it in summary.items if it.file_type == "md"]
        self.assertEqual(len(md_items), 2)
        self.assertEqual(md_items[0].status, "uploaded")
        self.assertEqual(md_items[1].status, "skipped")

    async def test_direct_image_url_bypasses_portrait_scan_filter(self):
        img_page = self.base_dir / "page_img"
        (img_page / "images").mkdir(parents=True, exist_ok=True)
        img_file = img_page / "images" / "notice_wide.png"
        img_file.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 100)

        meta = {
            "schema_version": "1.0",
            "source": {
                "url": "https://huce.edu.vn/notice_wide.png",
                "canonical_url": "https://huce.edu.vn/notice_wide.png",
                "domain": "huce.edu.vn",
                "type": "file",
            },
            "content": {
                "title": "Thông báo lịch thi",
                "published_at": None,
                "crawled_at": "2026-11-30T00:00:00Z",
                "markdown_file": "content.md",
                "content_hash": "imghash",
            },
            "media": {"pdfs": [], "images": []},
            "crawl": {"status": "success", "http_status": 200},
        }
        (img_page / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
        (img_page / "content.md").write_text(
            "# Thông báo lịch thi\n- **Nguồn:** https://huce.edu.vn/notice_wide.png\n---\n![notice](./images/notice_wide.png)\n",
            encoding="utf-8",
        )

        with (
            patch.object(CrawlIngestionAdapter, "_has_ocr_provider", return_value=True),
            patch.object(CrawlIngestionAdapter, "is_scanned_document_image", return_value=False),
            patch("api.services.ai.managers.ocr_manager.ocr_manager.ocr_image_bytes", new_callable=AsyncMock) as ocr_mock,
        ):
            ocr_mock.return_value = "Thông báo lịch thi học kỳ II năm học 2025-2026 cho sinh viên toàn trường."
            items = await self.adapter.ingest_page(
            img_page,
            auto_publish=False,
            selected_media={("image", "notice_wide.png")},
            )

        ocr_mock.assert_awaited_once()
        md_items = [it for it in items if it.file_type == "md"]
        self.assertEqual(len(md_items), 1)
        self.assertEqual(md_items[0].status, "uploaded")

    async def test_ingest_page_with_default_selected_media_keeps_images(self):
        images_dir = self.page_dir / "images"
        images_dir.mkdir(parents=True, exist_ok=True)
        (images_dir / "notice.jpg").write_bytes(b"image-bytes" * 2048)
        (self.page_dir / "content.md").write_text(
            (self.page_dir / "content.md").read_text(encoding="utf-8")
            + "\n\n![Ảnh thông báo](./images/notice.jpg)\n",
            encoding="utf-8",
        )

        with (
            patch.object(CrawlIngestionAdapter, "_has_ocr_provider", return_value=False),
            patch.object(CrawlIngestionAdapter, "is_scanned_document_image", return_value=False),
        ):
            results = await self.adapter.ingest_page(self.page_dir, auto_publish=False, selected_media=None)

        self.assertEqual([item.file_type for item in results], ["md", "pdf"])
        ingestion_data = json.loads((self.page_dir / "ingestion.json").read_text(encoding="utf-8"))
        self.assertIn({"kind": "image", "file_name": "notice.jpg"}, ingestion_data["selected_media"])
        self.assertEqual(len(ingestion_data["assets"]), 1)
        md_upload_call = self.mock_doc_service.storage_service.upload_file.await_args_list[0]
        self.assertIn("notice.jpg", md_upload_call.kwargs["file_bytes"].decode("utf-8"))

    def test_remove_unselected_image_links_respects_path_boundary(self):
        markdown = (
            "Đoạn 1\n\n"
            "![Keep](./images/my_img.png)\n\n"
            "![Drop](./images/img.png)\n\n"
            "![DropQuery](https://huce.edu.vn/images/img.png?v=1)\n"
        )
        cleaned = CrawlIngestionAdapter.remove_unselected_image_links(
            markdown,
            all_images=[Path("img.png"), Path("my_img.png")],
            selected_images=[Path("my_img.png")],
        )
        self.assertIn("![Keep](./images/my_img.png)", cleaned)
        self.assertNotIn("./images/img.png", cleaned)
        self.assertNotIn("img.png?v=1", cleaned)

