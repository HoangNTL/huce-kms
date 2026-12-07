from unittest.mock import AsyncMock

import pytest

from api.core.exceptions import BadRequestException
from api.services.document import DocumentService


def _make_service() -> DocumentService:
    return DocumentService(
        document_repo=AsyncMock(),
        chunk_repo=AsyncMock(),
        category_repo=AsyncMock(),
        embedder=AsyncMock(),
        vector_store=AsyncMock(),
        storage_service=AsyncMock(),
    )


async def test_preview_upload_extracts_pages_without_indexing():
    service = _make_service()
    service.parser.parse_async = AsyncMock(
        return_value=[
            {"page_number": 1, "text": "First page"},
            {"page_number": 2, "text": "Second page"},
        ]
    )
    service.ingestion.execute_indexing_pipeline = AsyncMock()

    preview = await service.preview_upload(b"source bytes", "policy.txt")

    assert preview.file_name == "policy.txt"
    assert preview.file_size == len(b"source bytes")
    assert [page.page_number for page in preview.pages] == [1, 2]
    assert preview.text == "--- Trang 1 ---\nFirst page\n\n--- Trang 2 ---\nSecond page"
    service.storage_service.upload_file.assert_not_awaited()
    service.ingestion.execute_indexing_pipeline.assert_not_awaited()


async def test_preview_upload_rejects_unsupported_file_before_parsing():
    service = _make_service()
    service.parser.parse_async = AsyncMock()

    with pytest.raises(BadRequestException, match="Unsupported file format"):
        await service.preview_upload(b"source bytes", "policy.html")

    service.parser.parse_async.assert_not_awaited()


async def test_preview_upload_rejects_empty_file():
    service = _make_service()
    service.parser.parse_async = AsyncMock()

    with pytest.raises(BadRequestException, match="Tệp tải lên đang trống"):
        await service.preview_upload(b"", "empty.txt")

    service.parser.parse_async.assert_not_awaited()
