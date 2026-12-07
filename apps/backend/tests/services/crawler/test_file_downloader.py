import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx

from api.services.crawler.core.file_downloader import (
    DownloadedFileResult,
    FileDownloader,
)
from api.services.crawler.exceptions import MediaDownloadException


class TestFileDownloader(unittest.TestCase):
    def test_retries_server_errors_with_shared_backoff_and_async_validation(self):
        async def run_test():
            with tempfile.TemporaryDirectory() as temp_dir:
                mock_client = MagicMock()
                statuses = iter([503, 200])
                file_bytes = b"%PDF-1.4 valid pdf content"

                class FakeStreamContext:
                    async def __aenter__(self):
                        status_code = next(statuses)
                        response = MagicMock()
                        response.is_redirect = False
                        response.status_code = status_code
                        response.headers = {"Content-Type": "application/pdf"}

                        async def aiter_bytes(chunk_size=8192):
                            yield file_bytes

                        response.aiter_bytes = aiter_bytes
                        return response

                    async def __aexit__(self, *args):
                        pass

                mock_client.stream.side_effect = lambda *args, **kwargs: FakeStreamContext()
                validator = AsyncMock(return_value=True)
                retry_waiter = AsyncMock()

                result = await FileDownloader.download_file_stream(
                    client=mock_client,
                    url="https://huce.edu.vn/retry.pdf",
                    dest_dir=Path(temp_dir),
                    media_type="pdf",
                    url_validator=validator,
                    max_retries=1,
                    retry_waiter=retry_waiter,
                )

                self.assertEqual(result.status, "success")
                self.assertEqual(mock_client.stream.call_count, 2)
                self.assertEqual(validator.await_count, 2)
                retry_waiter.assert_awaited_once_with(0, None)

        asyncio.run(run_test())

    def test_file_signature_validation(self):
        valid_pdf_bytes = b"%PDF-1.5 fake pdf content here"
        self.assertTrue(FileDownloader.validate_signature(valid_pdf_bytes, "pdf"))

        invalid_pdf_bytes = b"<html>Not a pdf</html>"
        self.assertFalse(FileDownloader.validate_signature(invalid_pdf_bytes, "pdf"))

        png_bytes = b"\x89PNG\r\n\x1a\n"
        self.assertTrue(FileDownloader.validate_signature(png_bytes, "image"))

    def test_sanitize_filename(self):
        dirty = "../../etc/passwd/Quyet_dinh 123 (HN).pdf"
        clean = FileDownloader.sanitize_filename(dirty, default_stem="document", default_ext=".pdf")
        self.assertEqual(clean, "Quyet_dinh_123_HN.pdf")

    def test_sanitize_filename_fallback_when_empty(self):
        clean = FileDownloader.sanitize_filename("???", default_stem="attachment", default_ext=".pdf")
        self.assertEqual(clean, "attachment.pdf")

    def test_google_drive_interstitial_confirmation(self):
        async def run_test():
            with tempfile.TemporaryDirectory() as temp_dir:
                dest_dir = Path(temp_dir)
                mock_client = MagicMock()

                interstitial_html = (
                    b"<!DOCTYPE html><html><body>"
                    b'<a href="/uc?export=download&confirm=abc123token&id=fileid">Download anyway</a>'
                    b"</body></html>"
                )
                pdf_bytes = b"%PDF-1.4 valid test pdf content"

                class FakeStreamContext:
                    def __init__(self, content: bytes, content_type: str = "text/html"):
                        self.content = content
                        self.content_type = content_type

                    async def __aenter__(self):
                        resp = MagicMock()
                        resp.is_redirect = False
                        resp.status_code = 200
                        resp.headers = {"Content-Type": self.content_type}

                        async def aiter_bytes(chunk_size=8192):
                            yield self.content

                        resp.aiter_bytes = aiter_bytes

                        async def aread():
                            return b""

                        resp.aread = aread
                        return resp

                    async def __aexit__(self, *args):
                        pass

                def fake_stream(method, url, **kwargs):
                    if "confirm=abc123token" in str(url):
                        return FakeStreamContext(pdf_bytes, "application/pdf")
                    return FakeStreamContext(interstitial_html, "text/html")

                mock_client.stream.side_effect = fake_stream

                result = await FileDownloader.download_file_stream(
                    client=mock_client,
                    url="https://drive.google.com/uc?export=download&id=fileid",
                    dest_dir=dest_dir,
                    media_type="pdf",
                    preferred_name="drive_doc.pdf",
                )

                self.assertEqual(result.status, "success")
                self.assertTrue(result.file_path.exists())
                self.assertEqual(result.file_path.read_bytes(), pdf_bytes)
                all_files = list(dest_dir.glob("*"))
                self.assertEqual(len(all_files), 1)
                self.assertEqual(all_files[0], result.file_path)

        asyncio.run(run_test())

    def test_content_disposition_filename_deduplication(self):
        async def run_test():
            with tempfile.TemporaryDirectory() as temp_dir:
                dest_dir = Path(temp_dir)
                (dest_dir / "report.pdf").write_bytes(b"%PDF-1.4 dummy 0")
                (dest_dir / "report_1.pdf").write_bytes(b"%PDF-1.4 dummy 1")

                mock_client = MagicMock()
                pdf_bytes = b"%PDF-1.4 new pdf content"

                class FakeStreamContext:
                    async def __aenter__(self):
                        resp = MagicMock()
                        resp.is_redirect = False
                        resp.status_code = 200
                        resp.headers = {
                            "Content-Type": "application/pdf",
                            "Content-Disposition": 'attachment; filename="report.pdf"',
                        }

                        async def aiter_bytes(chunk_size=8192):
                            yield pdf_bytes

                        resp.aiter_bytes = aiter_bytes

                        async def aread():
                            return b""

                        resp.aread = aread
                        return resp

                    async def __aexit__(self, *args):
                        pass

                mock_client.stream.return_value = FakeStreamContext()

                result = await FileDownloader.download_file_stream(
                    client=mock_client,
                    url="https://huce.edu.vn/doc.pdf",
                    dest_dir=dest_dir,
                    media_type="pdf",
                    preferred_name="temp.pdf",
                )

                self.assertEqual(result.status, "success")
                self.assertEqual(result.file_name, "report_2.pdf")
                self.assertTrue((dest_dir / "report_2.pdf").exists())

        asyncio.run(run_test())

    def test_content_length_exceeding_max_size_rejected_before_streaming(self):
        async def run_test():
            with tempfile.TemporaryDirectory() as temp_dir:
                dest_dir = Path(temp_dir)
                mock_client = MagicMock()
                iter_called = False

                class FakeStreamContext:
                    async def __aenter__(self):
                        resp = MagicMock()
                        resp.is_redirect = False
                        resp.status_code = 200
                        resp.headers = {
                            "Content-Type": "application/pdf",
                            "Content-Length": str(5 * 1024 * 1024),
                        }

                        async def aiter_bytes(chunk_size=8192):
                            nonlocal iter_called
                            iter_called = True
                            yield b"%PDF-1.4 data"

                        resp.aiter_bytes = aiter_bytes
                        return resp

                    async def __aexit__(self, *args):
                        pass

                mock_client.stream.return_value = FakeStreamContext()

                with self.assertRaises(MediaDownloadException):
                    await FileDownloader.download_file_stream(
                        client=mock_client,
                        url="https://huce.edu.vn/huge.pdf",
                        dest_dir=dest_dir,
                        media_type="pdf",
                        max_size_mb=1,
                    )

                self.assertFalse(iter_called)
                self.assertEqual(list(dest_dir.glob("*")), [])

        asyncio.run(run_test())

    def test_google_drive_interstitial_does_not_call_unbounded_aread(self):
        async def run_test():
            with tempfile.TemporaryDirectory() as temp_dir:
                dest_dir = Path(temp_dir)
                mock_client = MagicMock()
                aread_called = False
                chunks_yielded = 0

                class FakeHugeInterstitialContext:
                    async def __aenter__(self):
                        resp = MagicMock()
                        resp.is_redirect = False
                        resp.status_code = 200
                        resp.headers = {"Content-Type": "text/html"}

                        async def aiter_bytes(chunk_size=8192):
                            nonlocal chunks_yielded
                            chunks_yielded += 1
                            yield b"<!DOCTYPE html><html><body>"
                            for _ in range(200):
                                chunks_yielded += 1
                                yield b"x" * (64 * 1024)

                        resp.aiter_bytes = aiter_bytes

                        async def aread():
                            nonlocal aread_called
                            aread_called = True
                            return b"should never be called"

                        resp.aread = aread
                        return resp

                    async def __aexit__(self, *args):
                        pass

                mock_client.stream.return_value = FakeHugeInterstitialContext()

                with self.assertRaises(MediaDownloadException):
                    await FileDownloader.download_file_stream(
                        client=mock_client,
                        url="https://drive.google.com/uc?export=download&id=hugehtml",
                        dest_dir=dest_dir,
                        media_type="pdf",
                        max_size_mb=20,
                    )

                self.assertFalse(aread_called)
                self.assertLess(chunks_yielded, 20)

        asyncio.run(run_test())

    def test_retries_transient_http_error(self):
        async def run_test():
            with tempfile.TemporaryDirectory() as temp_dir:
                mock_client = MagicMock()
                attempts = 0
                file_bytes = b"%PDF-1.4 recovered after network glitch"

                class FlakyStreamContext:
                    async def __aenter__(self):
                        nonlocal attempts
                        attempts += 1
                        if attempts == 1:
                            raise httpx.ConnectTimeout("timed out")
                        response = MagicMock()
                        response.is_redirect = False
                        response.status_code = 200
                        response.headers = {"Content-Type": "application/pdf"}

                        async def aiter_bytes(chunk_size=65536):
                            yield file_bytes

                        response.aiter_bytes = aiter_bytes
                        return response

                    async def __aexit__(self, *args):
                        pass

                mock_client.stream.side_effect = lambda *args, **kwargs: FlakyStreamContext()
                retry_waiter = AsyncMock()

                result = await FileDownloader.download_file_stream(
                    client=mock_client,
                    url="https://huce.edu.vn/flaky.pdf",
                    dest_dir=Path(temp_dir),
                    media_type="pdf",
                    max_retries=1,
                    retry_waiter=retry_waiter,
                )

                self.assertEqual(result.status, "success")
                self.assertEqual(attempts, 2)
                retry_waiter.assert_awaited_once_with(0, None)

        asyncio.run(run_test())

    def test_buffers_small_chunks_before_signature_validation(self):
        async def run_test():
            with tempfile.TemporaryDirectory() as temp_dir:
                mock_client = MagicMock()
                received_chunk_sizes: list[int] = []
                small_chunks = [b"%", b"P", b"D", b"F", b"-1.4 ", b"x" * 40]

                class SmallChunkStreamContext:
                    async def __aenter__(self):
                        response = MagicMock()
                        response.is_redirect = False
                        response.status_code = 200
                        response.headers = {"Content-Type": "application/pdf"}

                        async def aiter_bytes(chunk_size=65536):
                            received_chunk_sizes.append(chunk_size)
                            for c in small_chunks:
                                yield c

                        response.aiter_bytes = aiter_bytes
                        return response

                    async def __aexit__(self, *args):
                        pass

                mock_client.stream.return_value = SmallChunkStreamContext()

                result = await FileDownloader.download_file_stream(
                    client=mock_client,
                    url="https://huce.edu.vn/small_chunks.pdf",
                    dest_dir=Path(temp_dir),
                    media_type="pdf",
                )

                self.assertEqual(result.status, "success")
                self.assertEqual(result.file_path.read_bytes(), b"".join(small_chunks))
                self.assertEqual(received_chunk_sizes, [65536])

        asyncio.run(run_test())

    def test_cancellation_cleans_up_partial_file_and_closes_stream(self):
        async def run_test():
            with tempfile.TemporaryDirectory() as temp_dir:
                dest_dir = Path(temp_dir)
                mock_client = MagicMock()
                stream_closed = False

                class CancellingStreamContext:
                    async def __aenter__(self):
                        response = MagicMock()
                        response.is_redirect = False
                        response.status_code = 200
                        response.headers = {"Content-Type": "application/pdf"}

                        async def aiter_bytes(chunk_size=65536):
                            yield b"%PDF-1.4 " + b"a" * 64
                            raise asyncio.CancelledError()

                        response.aiter_bytes = aiter_bytes
                        return response

                    async def __aexit__(self, *args):
                        nonlocal stream_closed
                        stream_closed = True

                mock_client.stream.return_value = CancellingStreamContext()

                with self.assertRaises(asyncio.CancelledError):
                    await FileDownloader.download_file_stream(
                        client=mock_client,
                        url="https://huce.edu.vn/cancelled.pdf",
                        dest_dir=dest_dir,
                        media_type="pdf",
                    )

                self.assertTrue(stream_closed)
                self.assertEqual(list(dest_dir.glob("*")), [])

        asyncio.run(run_test())


if __name__ == "__main__":
    unittest.main()



