from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from api.constants.enums import DocumentSourceType, DocumentStatus, UserRole
from api.core.dependencies import CurrentUser, get_current_user, get_db_session
from api.main import app
from api.v1.routes.documents import get_document_service


def _make_user(role: UserRole) -> CurrentUser:
    return CurrentUser(
        id=uuid4(),
        username=f"test_{role.name_str}",
        email=f"test_{role.name_str}@huce.edu.vn",
        full_name="Test User",
        role=role,
        is_active=True,
    )


@pytest.fixture(autouse=True)
def _reset_overrides():
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


async def test_upload_document_unauthenticated_returns_401():
    app.dependency_overrides[get_db_session] = lambda: AsyncMock()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post(
            "/api/v1/documents/upload",
            files={"file": ("sample.txt", b"hello huce", "text/plain")},
        )

    assert res.status_code == 401
    body = res.json()
    assert body["success"] is False
    assert body["code"] == "UNAUTHORIZED"


async def test_upload_document_non_admin_returns_403():
    regular_user = _make_user(UserRole.USER)
    app.dependency_overrides[get_current_user] = lambda: regular_user
    app.dependency_overrides[get_db_session] = lambda: AsyncMock()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post(
            "/api/v1/documents/upload",
            files={"file": ("sample.txt", b"hello huce", "text/plain")},
        )

    assert res.status_code == 403
    body = res.json()
    assert body["success"] is False
    assert body["code"] == "FORBIDDEN"


async def test_upload_document_admin_returns_202():
    admin_user = _make_user(UserRole.ADMIN)
    now = datetime.now(UTC)
    doc_id = uuid4()

    mock_doc = MagicMock(
        id=doc_id,
        title="Sample Doc",
        category_id=None,
        file_name="sample.txt",
        file_path="documents/sample.txt",
        file_size=10,
        file_type="txt",
        file_hash="a" * 64,
        source_url=None,
        source_type=DocumentSourceType.UPLOAD,
        status=DocumentStatus.PENDING,
        is_deprecated=False,
        doc_number=None,
        issued_date=None,
        deleted_at=None,
        created_by_id=admin_user.id,
        total_pages=0,
        chunk_count=0,
        error_message=None,
        created_at=now,
        updated_at=now,
        category=None,
    )
    mock_service = AsyncMock()
    mock_service.upload_and_process_document.return_value = mock_doc
    mock_db = AsyncMock()

    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    app.dependency_overrides[get_document_service] = lambda: mock_service

    with patch("api.v1.routes.documents.schedule_document_indexing") as mock_schedule:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.post(
                "/api/v1/documents/upload",
                files={"file": ("sample.txt", b"hello huce", "text/plain")},
                data={"title": "Sample Doc"},
            )

    assert res.status_code == 202
    body = res.json()
    assert body["success"] is True
    assert body["code"] == "DOCUMENT_QUEUED"
    mock_service.upload_and_process_document.assert_awaited_once()
    assert mock_service.upload_and_process_document.await_args.kwargs["created_by_id"] == admin_user.id
    mock_db.commit.assert_awaited_once()
    mock_schedule.assert_called_once_with(document_id=doc_id, chunk_strategy="legal_structural")
