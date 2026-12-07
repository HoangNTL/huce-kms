import unittest
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from api.constants.enums import DocumentStatus
from api.schemas.document import DocumentUpdate
from api.services.crawler.ingestion.adapter import CrawlIngestionAdapter
from api.services.document import DocumentService


class TestCrawlIngestionVersioning(unittest.IsolatedAsyncioTestCase):
    """Verify hash-change updates create new document versions instead of skipping."""

    async def test_markdown_hash_ignores_crawl_metadata_for_repeat_crawls(self):
        existing_id = uuid4()
        existing_doc = MagicMock(
            id=existing_id,
            file_path="documents/crawler/2026/12/x/article.md",
            chunk_count=0,
            version=1,
            status=DocumentStatus.UPLOADED,
        )
        doc_repo = AsyncMock()
        doc_repo.get_by_file_hash.return_value = existing_doc
        doc_service = AsyncMock()
        adapter = CrawlIngestionAdapter(document_service=doc_service, document_repo=doc_repo)
        markdown = (
            "# Thông báo\n\n"
            "- **Nguồn:** https://huce.edu.vn/thong-bao\n"
            "- **Ngày crawl:** 2026-12-05T10:00:00+00:00\n\n"
            "---\n\nNội dung thông báo không đổi."
        )
        repeated_markdown = markdown.replace(
            "2026-12-05T10:00:00+00:00",
            "2026-12-05T11:00:00+00:00",
        )
        expected_hash = adapter.compute_canonical_markdown_hash(markdown)

        result = await adapter._ingest_file(
            file_bytes=repeated_markdown.encode("utf-8"),
            file_name="article.md",
            title="Thông báo",
            file_type="md",
            source_url="https://huce.edu.vn/thong-bao",
            auto_publish=True,
        )

        doc_repo.get_by_file_hash.assert_awaited_once_with(expected_hash)
        self.assertEqual(result.status, "skipped")
        self.assertEqual(result.document_id, existing_id)
        doc_service.upload_and_process_document.assert_not_awaited()

    async def test_markdown_canonical_hash_is_used_when_indexing(self):
        document_id = uuid4()
        markdown = (
            "# Thông báo\n\n"
            "- **Nguồn:** https://huce.edu.vn/thong-bao\n"
            "- **Ngày crawl:** 2026-12-05T10:00:00+00:00\n\n"
            "---\n\nNội dung thông báo."
        )
        doc_repo = AsyncMock()
        doc_repo.get_by_file_hash.return_value = None
        doc_repo.get_by_source_url.return_value = []
        doc_service = AsyncMock()
        doc_service.upload_and_process_document.return_value = MagicMock(
            id=document_id,
            title="Thông báo",
            file_name="article.md",
            file_path="documents/crawler/2026/12/x/article.md",
            chunk_count=1,
        )
        adapter = CrawlIngestionAdapter(document_service=doc_service, document_repo=doc_repo)

        await adapter._ingest_file(
            file_bytes=markdown.encode("utf-8"),
            file_name="article.md",
            title="Thông báo",
            file_type="md",
            source_url="https://huce.edu.vn/thong-bao",
            auto_publish=True,
        )

        expected_hash = adapter.compute_canonical_markdown_hash(markdown)
        doc_repo.get_by_file_hash.assert_awaited_once_with(expected_hash)
        self.assertEqual(
            doc_service.upload_and_process_document.await_args.kwargs["deduplication_hash"],
            expected_hash,
        )

    async def test_identical_content_hash_is_skipped(self):
        existing_id = uuid4()
        existing_doc = MagicMock(
            id=existing_id,
            file_path="documents/crawler/2026/12/x/quyche.pdf",
            chunk_count=12,
            version=1,
            status=DocumentStatus.INDEXED,
        )

        doc_repo = AsyncMock()
        doc_repo.get_by_file_hash.return_value = existing_doc
        doc_service = AsyncMock()

        adapter = CrawlIngestionAdapter(document_service=doc_service, document_repo=doc_repo)
        res = await adapter._ingest_file(
            file_bytes=b"%PDF-1.4 identical",
            file_name="quyche.pdf",
            title="Quy chế đào tạo",
            file_type="pdf",
            source_url="https://huce.edu.vn/quy-che",
            auto_publish=True,
        )

        self.assertEqual(res.status, "skipped")
        self.assertEqual(res.document_id, existing_id)
        self.assertEqual(res.version, 1)
        self.assertFalse(res.needs_indexing)
        doc_service.upload_and_process_document.assert_not_awaited()

    async def test_changed_content_same_source_url_auto_publish_creates_v2_and_deprecates_v1(self):
        v1_id = uuid4()
        v2_id = uuid4()
        v1_doc = MagicMock(
            id=v1_id,
            title="Quy chế đào tạo",
            file_name="quyche.pdf",
            file_path="documents/crawler/2026/11/v1/quyche.pdf",
            file_type="pdf",
            version=1,
            is_deprecated=False,
        )

        doc_repo = AsyncMock()
        doc_repo.get_by_file_hash.return_value = None
        doc_repo.get_by_source_url.return_value = [v1_doc]

        doc_service = AsyncMock()
        doc_service.upload_and_process_document.return_value = MagicMock(
            id=v2_id,
            title="Quy chế đào tạo",
            file_name="quyche.pdf",
            file_path="documents/crawler/2026/12/v2/quyche.pdf",
            chunk_count=18,
        )

        adapter = CrawlIngestionAdapter(document_service=doc_service, document_repo=doc_repo)
        res = await adapter._ingest_file(
            file_bytes=b"%PDF-1.4 updated regulation content",
            file_name="quyche.pdf",
            title="Quy chế đào tạo",
            file_type="pdf",
            source_url="https://huce.edu.vn/quy-che",
            auto_publish=True,
        )

        self.assertEqual(res.status, "indexed")
        self.assertEqual(res.document_id, v2_id)
        self.assertEqual(res.version, 2)
        self.assertEqual(res.previous_document_id, v1_id)
        self.assertFalse(res.needs_indexing)

        upload_kwargs = doc_service.upload_and_process_document.await_args.kwargs
        self.assertEqual(upload_kwargs["version"], 2)
        self.assertEqual(upload_kwargs["parent_document_id"], v1_id)

        doc_service.update_document.assert_awaited_once_with(v1_id, DocumentUpdate(is_deprecated=True))

    async def test_changed_content_same_source_url_staging_sets_needs_indexing_without_deprecating_v1(self):
        v1_id = uuid4()
        v1_doc = MagicMock(
            id=v1_id,
            title="Quy chế đào tạo",
            file_name="quyche.pdf",
            file_type="pdf",
            version=2,
            is_deprecated=False,
        )

        doc_repo = AsyncMock()
        doc_repo.session = AsyncMock()
        doc_repo.get_by_file_hash.return_value = None
        doc_repo.get_by_source_url.return_value = [v1_doc]

        async def _fake_create(doc):
            return doc

        doc_repo.create.side_effect = _fake_create

        doc_service = AsyncMock()
        doc_service.storage_service = AsyncMock()
        doc_service.storage_service.upload_file.return_value = "documents/crawler/2026/12/v3/quyche.pdf"

        adapter = CrawlIngestionAdapter(document_service=doc_service, document_repo=doc_repo)
        res = await adapter._ingest_file(
            file_bytes=b"%PDF-1.4 v3 staged draft",
            file_name="quyche.pdf",
            title="Quy chế đào tạo",
            file_type="pdf",
            source_url="https://huce.edu.vn/quy-che",
            auto_publish=False,
        )

        self.assertEqual(res.status, "uploaded")
        self.assertEqual(res.version, 3)
        self.assertEqual(res.previous_document_id, v1_id)
        self.assertTrue(res.needs_indexing)

        created_arg = doc_repo.create.await_args.args[0]
        self.assertEqual(created_arg.version, 3)
        self.assertEqual(created_arg.parent_document_id, v1_id)
        self.assertEqual(created_arg.status, DocumentStatus.UPLOADED)
        # Predecessor must NOT be deprecated while new version is still unindexed draft
        doc_service.update_document.assert_not_awaited()

    async def test_process_document_auto_deprecates_parent_after_indexing(self):
        v1_id = uuid4()
        v2_id = uuid4()

        v1_doc = MagicMock(id=v1_id, is_deprecated=False)
        v2_indexed = MagicMock(
            id=v2_id,
            status=DocumentStatus.INDEXED,
            parent_document_id=v1_id,
            version=2,
            file_path="documents/crawler/2026/12/v2/quyche.pdf",
            file_name="quyche.pdf",
        )

        doc_repo = AsyncMock()
        doc_repo.get_by_id.return_value = v1_doc
        svc = DocumentService(
            document_repo=doc_repo,
            chunk_repo=AsyncMock(),
            category_repo=AsyncMock(),
            embedder=AsyncMock(),
            vector_store=AsyncMock(),
            storage_service=AsyncMock(),
        )
        svc.ingestion = AsyncMock()
        svc.ingestion.process_document.return_value = v2_indexed
        svc.update_document = AsyncMock()
        svc._build_document_response = AsyncMock(return_value=MagicMock(id=v2_id))

        await svc.process_document(document_id=v2_id, run_in_background=False)

        svc.update_document.assert_awaited_once_with(v1_id, DocumentUpdate(is_deprecated=True))


if __name__ == "__main__":
    unittest.main()
