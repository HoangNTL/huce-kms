import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from api.core.config import settings
from api.services.crawler.core.engine import CrawlerCoreEngine
from api.services.crawler.core.fetcher import FetchResponse
from api.services.crawler.core.file_downloader import DownloadedFileResult
from api.services.crawler.schemas import CrawlResult, PageMetadata

MOCK_HTML = """
<!DOCTYPE html>
<html>
<head><title>Quy chế công tác sinh viên</title></head>
<body>
    <main>
        <h1>Quy chế công tác sinh viên</h1>
        <p>Nội dung quy chế sinh viên chi tiết.</p>
        <a href="https://ctsv.huce.edu.vn/qc.pdf">Tải file PDF</a>
    </main>
</body>
</html>
"""


class TestCrawlerEngine(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.engine = CrawlerCoreEngine(base_data_dir=Path(self.temp_dir.name), check_dns=False)

    def tearDown(self):
        self.temp_dir.cleanup()

    @patch("api.services.crawler.core.fetcher.HttpFetcher.fetch_html", new_callable=AsyncMock)
    @patch("api.services.crawler.core.file_downloader.FileDownloader.download_file_stream", new_callable=AsyncMock)
    async def test_crawl_page_orchestration(self, mock_download, mock_fetch):
        mock_fetch.return_value = FetchResponse(
            status_code=200,
            html=MOCK_HTML,
            final_url="https://ctsv.huce.edu.vn/quy-che",
        )
        fake_pdf = Path(self.temp_dir.name) / "qc.pdf"
        fake_pdf.write_bytes(b"%PDF-1.5 fake")
        mock_download.return_value = DownloadedFileResult(
            file_name="qc.pdf",
            file_path=fake_pdf,
            file_size=1024,
            file_hash="sha256:dummy",
            mime_type="application/pdf",
            status="success",
        )

        result = await self.engine.crawl_url("https://ctsv.huce.edu.vn/quy-che")
        self.assertEqual(result.status, "success")
        self.assertEqual(result.title, "Quy chế công tác sinh viên")
        self.assertEqual(result.pdf_count, 1)
        self.assertTrue(result.artifact_dir.exists())
        self.assertTrue((result.artifact_dir / "content.md").exists())
        self.assertTrue((result.artifact_dir / "metadata.json").exists())

    @patch("api.services.crawler.core.fetcher.HttpFetcher.fetch_html", new_callable=AsyncMock)
    async def test_crawl_direct_pdf_url_saves_binary_cleanly(self, mock_fetch):
        mock_fetch.return_value = FetchResponse(
            status_code=200,
            html="",
            final_url="https://daotao.huce.edu.vn/files/QD_1053.pdf",
            content_type="application/pdf",
            raw_bytes=b"%PDF-1.5 direct binary pdf content",
        )
        result = await self.engine.crawl_url("https://daotao.huce.edu.vn/files/QD_1053.pdf")
        self.assertEqual(result.status, "success")
        self.assertEqual(result.pdf_count, 1)
        self.assertTrue((result.artifact_dir / "pdfs" / "QD_1053.pdf").exists())
        md_text = (result.artifact_dir / "content.md").read_text(encoding="utf-8")
        self.assertIn("QD_1053.pdf", md_text)

    @patch("api.services.crawler.core.fetcher.HttpFetcher.fetch_html", new_callable=AsyncMock)
    async def test_crawl_direct_image_url_saves_image_cleanly(self, mock_fetch):
        mock_fetch.return_value = FetchResponse(
            status_code=200,
            html="",
            final_url="https://ctsv.huce.edu.vn/uploads/thong-bao.png",
            content_type="image/png",
            raw_bytes=b"\x89PNG\r\n\x1a\nfake-png-content",
        )
        result = await self.engine.crawl_url("https://ctsv.huce.edu.vn/uploads/thong-bao.png")
        self.assertEqual(result.status, "success")
        self.assertEqual(result.image_count, 1)
        self.assertEqual(result.pdf_count, 0)
        self.assertTrue((result.artifact_dir / "images" / "thong-bao.png").exists())

    @patch("api.services.crawler.core.fetcher.HttpFetcher.fetch_html", new_callable=AsyncMock)
    @patch("api.services.crawler.core.file_downloader.FileDownloader.download_file_stream", new_callable=AsyncMock)
    async def test_not_modified_response_reuses_existing_artifacts(self, mock_download, mock_fetch):
        url = "https://ctsv.huce.edu.vn/quy-che"
        page_dir = self.engine.storage.prepare_page_dir(url)
        metadata = PageMetadata(
            source_url=url,
            canonical_url=url,
            domain="ctsv.huce.edu.vn",
            title="Cached regulation",
            content_hash="sha256:cached",
        )
        self.engine.storage.save_page(
            url=url,
            metadata=metadata,
            raw_html="<html>cached</html>",
            markdown_content="cached markdown",
        )
        mock_fetch.return_value = FetchResponse(
            status_code=304,
            html="",
            final_url=url,
            etag='"revision-1"',
            last_modified="Wed, 21 Oct 2015 07:28:00 GMT",
            not_modified=True,
        )

        result = await self.engine.crawl_url(
            url,
            skip_media=True,
            conditional_headers={"etag": '"revision-1"'},
        )

        self.assertTrue(result.not_modified)
        self.assertEqual(result.content_hash, "sha256:cached")
        self.assertEqual(result.title, "Cached regulation")
        self.assertEqual((page_dir / "content.md").read_text(encoding="utf-8"), "cached markdown")
        mock_fetch.assert_awaited_once_with(
            url,
            etag='"revision-1"',
            last_modified=None,
            validator_url=None,
        )
        mock_download.assert_not_awaited()

    @patch("api.services.crawler.core.fetcher.HttpFetcher.fetch_html", new_callable=AsyncMock)
    async def test_not_modified_without_local_artifacts_retries_unconditionally(self, mock_fetch):
        url = "https://ctsv.huce.edu.vn/new-page"
        mock_fetch.side_effect = [
            FetchResponse(status_code=304, html="", final_url=url, not_modified=True),
            FetchResponse(status_code=200, html=MOCK_HTML, final_url=url),
        ]

        result = await self.engine.crawl_url(
            url,
            skip_media=True,
            conditional_headers={"etag": '"revision-1"'},
        )

        self.assertFalse(result.not_modified)
        self.assertEqual(result.status, "success")
        self.assertEqual(mock_fetch.await_args_list[0].kwargs["etag"], '"revision-1"')
        self.assertEqual(mock_fetch.await_args_list[1].args, (url,))

    @patch("api.services.crawler.core.fetcher.HttpFetcher.fetch_html", new_callable=AsyncMock)
    async def test_fresh_crawl_removes_stale_media_artifacts(self, mock_fetch):
        url = "https://ctsv.huce.edu.vn/quy-che"
        image_dir = self.engine.storage.prepare_page_dir(url) / "images"
        stale_image = image_dir / "datn_f_9.jpg"
        stale_image.write_bytes(b"old duplicate")
        mock_fetch.return_value = FetchResponse(
            status_code=200,
            html="<html><main><p>Thông báo mới không còn ảnh cũ trên trang.</p></main></html>",
            final_url=url,
        )

        result = await self.engine.crawl_url(url)

        self.assertEqual(result.image_count, 0)
        self.assertFalse(stale_image.exists())

    async def test_crawl_batch_passes_cached_validators_to_each_url(self):
        url = "https://ctsv.huce.edu.vn/quy-che"
        result = CrawlResult(
            url=url,
            status="success",
            title="Cached regulation",
            artifact_dir=self.engine.storage.get_page_dir(url),
        )

        with patch.object(self.engine, "crawl_url", new_callable=AsyncMock, return_value=result) as crawl_url:
            await self.engine.crawl_batch(
                urls=[url],
                session_id="batch_conditional",
                conditional_headers_by_url={
                    url: {
                        "etag": '"revision-1"',
                        "validator_url": "https://ctsv.huce.edu.vn/quy-che",
                    }
                },
            )

        crawl_url.assert_awaited_once_with(
            url=url,
            skip_media=False,
            session_id="batch_conditional",
            conditional_headers={
                "etag": '"revision-1"',
                "validator_url": "https://ctsv.huce.edu.vn/quy-che",
            },
        )

    async def test_crawl_batch_rejects_sessions_above_url_limit(self):
        with (
            patch.object(settings, "CRAWLER_MAX_URLS_PER_SESSION", 1),
            self.assertRaisesRegex(ValueError, "maximum is 1"),
        ):
            await self.engine.crawl_batch(
                urls=["https://huce.edu.vn/one", "https://huce.edu.vn/two"]
            )

    @patch("api.services.crawler.core.fetcher.HttpFetcher.fetch_html", new_callable=AsyncMock)
    async def test_skip_media_clears_stale_media_artifacts(self, mock_fetch):
        url = "https://ctsv.huce.edu.vn/quy-che"
        page_dir = self.engine.storage.prepare_page_dir(url)
        stale_pdf = page_dir / "pdfs" / "old.pdf"
        stale_img = page_dir / "images" / "old.png"
        stale_pdf.write_bytes(b"%PDF-1.4 old")
        stale_img.write_bytes(b"\x89PNG\r\n\x1a\nold")
        mock_fetch.return_value = FetchResponse(
            status_code=200,
            html="<html><main><p>Nội dung văn bản mới.</p></main></html>",
            final_url=url,
        )

        await self.engine.crawl_url(url, skip_media=True)

        self.assertFalse(stale_pdf.exists())
        self.assertFalse(stale_img.exists())

    @patch("api.services.crawler.core.fetcher.HttpFetcher.fetch_html", new_callable=AsyncMock)
    async def test_direct_binary_crawl_clears_stale_media_and_uses_file_hash(self, mock_fetch):
        url = "https://daotao.huce.edu.vn/files/QD_1053.pdf"
        page_dir = self.engine.storage.prepare_page_dir(url)
        stale_img = page_dir / "images" / "stale.png"
        stale_pdf = page_dir / "pdfs" / "stale.pdf"
        stale_img.write_bytes(b"\x89PNG\r\n\x1a\nstale")
        stale_pdf.write_bytes(b"%PDF-1.4 stale")

        raw_bytes = b"%PDF-1.5 deterministic direct binary content"
        expected_hash = f"sha256:{hashlib.sha256(raw_bytes).hexdigest()}"
        mock_fetch.return_value = FetchResponse(
            status_code=200,
            html="",
            final_url=url,
            content_type="application/pdf",
            raw_bytes=raw_bytes,
        )

        result = await self.engine.crawl_url(url)

        self.assertFalse(stale_img.exists())
        self.assertFalse(stale_pdf.exists())
        self.assertEqual(result.content_hash, expected_hash)

    @patch("api.services.crawler.core.fetcher.HttpFetcher.fetch_html", new_callable=AsyncMock)
    async def test_html_content_hash_is_stable_across_crawled_at_timestamps(self, mock_fetch):
        url = "https://ctsv.huce.edu.vn/stable-page"
        mock_fetch.return_value = FetchResponse(
            status_code=200,
            html="<html><head><title>Ổn định</title></head><body><main><p>Nội dung không đổi.</p></main></body></html>",
            final_url=url,
        )

        first = await self.engine.crawl_url(url, skip_media=True)
        second = await self.engine.crawl_url(url, skip_media=True)

        self.assertEqual(first.content_hash, second.content_hash)
