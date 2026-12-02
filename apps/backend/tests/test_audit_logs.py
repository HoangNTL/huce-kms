"""Unit and API tests for T5a: audit_logs model, write_audit_log helper, admin endpoint, and housekeeping --audit-days."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from api.constants.enums import UserRole
from api.core.audit import MAX_STRING_LENGTH, sanitize_audit_metadata, write_audit_log
from api.core.dependencies import CurrentUser, get_current_user, get_db_session
from api.main import app
from api.models.audit_log import AuditLog
from scripts.housekeeping import clean_audit_logs


def _make_user(role: UserRole) -> CurrentUser:
    return CurrentUser(
        id=uuid4(),
        username=f"audit_{role.name_str}",
        email=f"audit_{role.name_str}@huce.edu.vn",
        full_name="Audit Test User",
        role=role,
        is_active=True,
    )


def _make_nested_session(*, fail_flush: bool = False) -> MagicMock:
    session = MagicMock()
    session.add = MagicMock()
    session.flush = AsyncMock(side_effect=RuntimeError("db write failed") if fail_flush else None)
    session.commit = AsyncMock()
    session.rollback = AsyncMock()

    @asynccontextmanager
    async def _begin_nested():
        yield

    session.begin_nested = _begin_nested
    return session


@pytest.fixture(autouse=True)
def _reset_overrides():
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


def test_sanitize_audit_metadata_strips_sensitive_keys_and_truncates() -> None:
    raw = {
        "file_name": "quy_che.pdf",
        "password": "secret-password",
        "access_token": "jwt.token.here",
        "api_key": "sk-12345",
        "Authorization": "Bearer abc",
        "nested": {
            "client_secret": "top-secret",
            "safe_note": "x" * (MAX_STRING_LENGTH + 50),
        },
        "file_bytes": b"raw binary",
    }

    cleaned = sanitize_audit_metadata(raw)

    assert cleaned is not None
    assert cleaned["file_name"] == "quy_che.pdf"
    assert "password" not in cleaned
    assert "access_token" not in cleaned
    assert "api_key" not in cleaned
    assert "Authorization" not in cleaned
    assert "file_bytes" not in cleaned
    assert "client_secret" not in cleaned["nested"]
    assert cleaned["nested"]["safe_note"].endswith("...")
    assert len(cleaned["nested"]["safe_note"]) == MAX_STRING_LENGTH + 3


@pytest.mark.asyncio
async def test_write_audit_log_success_writes_in_same_session_savepoint() -> None:
    session = _make_nested_session(fail_flush=False)
    actor_id = uuid4()
    doc_id = uuid4()

    entry = await write_audit_log(
        session,
        action="document.upload",
        user_id=actor_id,
        target_type="document",
        target_id=doc_id,
        extra={"file_name": "test.pdf", "password": "must-not-be-saved"},
        ip="127.0.0.1",
        request_id="req-1234",
    )

    assert entry is not None
    assert isinstance(entry, AuditLog)
    assert entry.action == "document.upload"
    assert entry.user_id == actor_id
    assert entry.target_type == "document"
    assert entry.target_id == str(doc_id)
    assert entry.ip == "127.0.0.1"
    assert entry.request_id == "req-1234"
    assert entry.extra == {"file_name": "test.pdf"}
    session.add.assert_called_once_with(entry)
    session.flush.assert_awaited_once()


@pytest.mark.asyncio
async def test_write_audit_log_error_does_not_break_main_operation(
    caplog: pytest.LogCaptureFixture,
) -> None:
    session = _make_nested_session(fail_flush=True)

    with caplog.at_level(logging.WARNING, logger="huce_kms.audit"):
        result = await write_audit_log(
            session,
            action="document.delete",
            user_id=uuid4(),
            target_type="document",
            target_id=uuid4(),
        )

    assert result is None
    assert "Failed to write audit log" in caplog.text


@pytest.mark.asyncio
async def test_admin_audit_logs_endpoint_auth_401_and_403() -> None:
    app.dependency_overrides[get_db_session] = lambda: AsyncMock()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        unauth = await client.get("/api/v1/admin/audit-logs")
    assert unauth.status_code == 401

    regular_user = _make_user(UserRole.USER)
    app.dependency_overrides[get_current_user] = lambda: regular_user
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        forbidden = await client.get("/api/v1/admin/audit-logs")
    assert forbidden.status_code == 403


@pytest.mark.asyncio
async def test_admin_audit_logs_endpoint_pagination_and_filters() -> None:
    admin_user = _make_user(UserRole.ADMIN)
    actor_id = uuid4()
    now = datetime(2026, 12, 2, 13, 0, 0, tzinfo=UTC)

    sample_row = AuditLog(
        id=uuid4(),
        user_id=actor_id,
        action="document.upload",
        target_type="document",
        target_id=str(uuid4()),
        extra={"file_name": "thong_bao.pdf"},
        ip="127.0.0.1",
        request_id="abcd1234",
        created_at=now,
    )

    count_res = MagicMock()
    count_res.scalar_one.return_value = 1

    scalars_mock = MagicMock()
    scalars_mock.all.return_value = [sample_row]
    data_res = MagicMock()
    data_res.scalars.return_value = scalars_mock

    db_session = AsyncMock()
    db_session.execute.side_effect = [count_res, data_res]

    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_db_session] = lambda: db_session

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get(
            "/api/v1/admin/audit-logs",
            params={
                "skip": 0,
                "limit": 10,
                "user_id": str(actor_id),
                "action": "document.upload",
                "from_date": "2026-12-01T00:00:00Z",
                "to_date": "2026-12-03T00:00:00Z",
            },
        )

    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    assert body["data"]["pagination"]["total"] == 1
    assert len(body["data"]["items"]) == 1
    item = body["data"]["items"][0]
    assert item["action"] == "document.upload"
    assert item["user_id"] == str(actor_id)
    assert item["metadata"] == {"file_name": "thong_bao.pdf"}
    assert item["request_id"] == "abcd1234"
    assert db_session.execute.await_count == 2


@pytest.mark.asyncio
async def test_housekeeping_clean_audit_logs_default_disabled_and_apply() -> None:
    session = AsyncMock()
    # audit_days=0 disables cleanup without querying DB
    matched, deleted = await clean_audit_logs(session, audit_days=0, apply=True)
    assert (matched, deleted) == (0, 0)
    session.execute.assert_not_awaited()

    # dry-run counts without deleting
    count_res = MagicMock()
    count_res.scalar_one.return_value = 7
    session.execute.side_effect = [count_res]
    matched_dry, deleted_dry = await clean_audit_logs(session, audit_days=90, apply=False)
    assert (matched_dry, deleted_dry) == (7, 0)
    session.commit.assert_not_awaited()

    # --apply deletes matched rows and commits
    count_res_2 = MagicMock()
    count_res_2.scalar_one.return_value = 7
    del_res = MagicMock()
    del_res.rowcount = 7
    session.execute.side_effect = [count_res_2, del_res]
    matched_apply, deleted_apply = await clean_audit_logs(session, audit_days=90, apply=True)
    assert (matched_apply, deleted_apply) == (7, 7)
    session.commit.assert_awaited_once()
