import asyncio
import time
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from api.constants.enums import UserRole
from api.core.config import settings
from api.core.dependencies import CurrentUser, get_current_user
from api.main import app
from api.repositories.dashboard import (
    ChatAndFeedbackAggregateRow,
    CrawlerSessionAggregateRow,
    DocumentAggregateRow,
    UserAndCatalogAggregateRow,
)
from api.schemas.dashboard import ServiceHealthStatus
from api.services.ai.fallback.cooldown_tracker import CooldownTracker
from api.services.crawler.registry.review_queue import ReviewQueueManager
from api.services.dashboard import (
    DashboardHealthCache,
    DashboardService,
    DashboardStatsCache,
    clear_dashboard_stats_cache,
    compute_vn_date_windows,
)
from api.v1.routes.dashboard import get_dashboard_service


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _make_mock_repo(
    *,
    likes: int = 0,
    dislikes: int = 0,
    daily_rows: list[tuple[date, int]] | None = None,
) -> AsyncMock:
    repo = AsyncMock()
    repo.ping.return_value = None
    repo.get_document_aggregates.return_value = DocumentAggregateRow(
        total_documents=10,
        total_file_size_bytes=2048,
        uploaded=1,
        pending=1,
        processing=1,
        indexed=6,
        failed=1,
    )
    repo.get_documents_by_category.return_value = [
        (str(uuid4()), "Quy chế đào tạo", 6),
        (None, "Chưa phân loại", 4),
    ]
    repo.get_user_and_catalog_counts.return_value = UserAndCatalogAggregateRow(
        total_users=20,
        active_users=18,
        total_categories=5,
        total_chunks=120,
        total_conversations=15,
    )
    repo.get_chat_and_feedback_aggregates.return_value = ChatAndFeedbackAggregateRow(
        questions_today=4,
        questions_last_7_days=19,
        likes=likes,
        dislikes=dislikes,
    )
    repo.get_daily_question_series.return_value = daily_rows if daily_rows is not None else []
    repo.get_crawler_session_aggregates.return_value = CrawlerSessionAggregateRow(
        recent_sessions_7d=3,
        in_progress_sessions=1,
        failed_sessions=1,
        interrupted_sessions=0,
    )
    return repo


def _make_mock_vector_store(*, delay: float = 0.0, error: Exception | None = None) -> MagicMock:
    store = MagicMock()
    client = AsyncMock()

    async def _get_collections():
        if delay > 0:
            await asyncio.sleep(delay)
        if error is not None:
            raise error
        return []

    client.get_collections.side_effect = _get_collections
    store.get_client.return_value = client
    return store


def _make_mock_storage(*, bucket_exists: bool = True, error: Exception | None = None) -> MagicMock:
    storage = MagicMock()
    storage.backend = "minio"
    storage.bucket_name = "huce-kms-documents"
    minio_client = MagicMock()

    def _bucket_exists(name: str) -> bool:
        if error is not None:
            raise error
        return bucket_exists

    minio_client.bucket_exists.side_effect = _bucket_exists
    storage._minio_client = minio_client
    storage.client = minio_client
    storage.health_client = minio_client
    return storage


@pytest.fixture(autouse=True)
def _clean_state():
    app.dependency_overrides.clear()
    clear_dashboard_stats_cache()
    yield
    app.dependency_overrides.clear()
    clear_dashboard_stats_cache()


async def test_dashboard_zero_fill_7d_series_and_vn_timezone_boundaries(tmp_path: Path):
    # 2026-12-01 17:30 UTC == 2026-12-02 00:30 Asia/Ho_Chi_Minh (already next calendar day in VN!)
    fixed_utc = datetime(2026, 12, 1, 17, 30, 0, tzinfo=UTC)
    start_vn, end_vn, today_start_utc, week_start_utc, end_utc = compute_vn_date_windows(fixed_utc)

    assert end_vn == date(2026, 12, 2)
    assert start_vn == date(2026, 11, 26)
    assert today_start_utc == datetime(2026, 12, 1, 17, 0, 0, tzinfo=UTC)
    assert week_start_utc == datetime(2026, 11, 25, 17, 0, 0, tzinfo=UTC)
    assert end_utc == datetime(2026, 12, 2, 17, 0, 0, tzinfo=UTC)

    repo = _make_mock_repo(
        daily_rows=[(date(2026, 11, 27), 5), (date(2026, 12, 2), 3)],
    )
    svc = DashboardService(
        repo=repo,
        vector_store=_make_mock_vector_store(),
        storage_service=_make_mock_storage(),
        review_queue_manager=ReviewQueueManager(queue_dir=tmp_path),
        stats_cache=DashboardStatsCache(),
        now_provider=lambda: fixed_utc,
    )

    stats = await svc.get_dashboard_stats()
    assert len(stats.questions_per_day_7d) == 7
    assert [(p.date, p.count) for p in stats.questions_per_day_7d] == [
        ("2026-11-26", 0),
        ("2026-11-27", 5),
        ("2026-11-28", 0),
        ("2026-11-29", 0),
        ("2026-11-30", 0),
        ("2026-12-01", 0),
        ("2026-12-02", 3),
    ]


async def test_dashboard_satisfaction_rate_null_when_no_feedback_and_computed_with_sample(
    tmp_path: Path,
):
    svc_empty = DashboardService(
        repo=_make_mock_repo(likes=0, dislikes=0),
        vector_store=_make_mock_vector_store(),
        storage_service=_make_mock_storage(),
        review_queue_manager=ReviewQueueManager(queue_dir=tmp_path),
        stats_cache=DashboardStatsCache(),
    )
    res_empty = await svc_empty.get_dashboard_stats()
    assert res_empty.feedback.sample_size == 0
    assert res_empty.feedback.satisfaction_rate is None

    svc_rated = DashboardService(
        repo=_make_mock_repo(likes=3, dislikes=1),
        vector_store=_make_mock_vector_store(),
        storage_service=_make_mock_storage(),
        review_queue_manager=ReviewQueueManager(queue_dir=tmp_path),
        stats_cache=DashboardStatsCache(),
    )
    res_rated = await svc_rated.get_dashboard_stats()
    assert res_rated.feedback.sample_size == 4
    assert res_rated.feedback.satisfaction_rate == 0.75


async def test_dashboard_health_timeout_and_no_exception_leak(tmp_path: Path):
    repo = _make_mock_repo()
    repo.ping.side_effect = RuntimeError("FATAL: password authentication failed for secret_db_pw")

    svc = DashboardService(
        repo=repo,
        vector_store=_make_mock_vector_store(delay=0.5),
        storage_service=_make_mock_storage(bucket_exists=True),
        review_queue_manager=ReviewQueueManager(queue_dir=tmp_path),
        stats_cache=DashboardStatsCache(),
        health_timeout_seconds=0.05,
    )

    stats = await svc.get_dashboard_stats()
    by_name = {s.name: s for s in stats.services}

    assert by_name["FastAPI Backend"].status == ServiceHealthStatus.HEALTHY
    assert by_name["MinIO Object Storage"].status == ServiceHealthStatus.HEALTHY
    assert by_name["Qdrant Vector DB"].status == ServiceHealthStatus.DOWN
    assert by_name["Qdrant Vector DB"].error_code == "QDRANT_TIMEOUT"
    assert by_name["PostgreSQL Database"].status == ServiceHealthStatus.DOWN
    assert by_name["PostgreSQL Database"].error_code == "POSTGRES_UNAVAILABLE"
    assert "secret_db_pw" not in (by_name["PostgreSQL Database"].details or "")


async def test_dashboard_ai_providers_read_only_without_mutating_tracker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(settings, "GROQ_API_KEY", "test-groq-key")
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", None)

    tracker = CooldownTracker()
    # Active cooldown on groq, already-expired cooldown on gemini
    tracker._cooldowns["groq"] = time.time() + 120.0
    tracker._cooldowns["gemini"] = time.time() - 10.0

    svc = DashboardService(
        repo=_make_mock_repo(),
        vector_store=_make_mock_vector_store(),
        storage_service=_make_mock_storage(),
        review_queue_manager=ReviewQueueManager(queue_dir=tmp_path),
        tracker=tracker,
        stats_cache=DashboardStatsCache(),
    )

    stats = await svc.get_dashboard_stats()
    by_name = {s.name: s for s in stats.services}

    assert by_name["Google Gemini AI"].status == ServiceHealthStatus.HEALTHY
    assert by_name["Google Gemini AI"].cooldown_until is None
    assert by_name["Groq AI"].status == ServiceHealthStatus.DEGRADED
    assert by_name["Groq AI"].error_code == "AI_PROVIDER_COOLDOWN"
    assert by_name["Groq AI"].cooldown_until is not None
    assert by_name["OpenRouter AI"].status == ServiceHealthStatus.DEGRADED
    assert by_name["OpenRouter AI"].error_code == "AI_PROVIDER_NOT_CONFIGURED"

    # Read-only guarantee: expired entry was NOT deleted from tracker._cooldowns
    assert "gemini" in tracker._cooldowns
    assert "groq" in tracker._cooldowns


async def test_dashboard_review_queue_corrupt_json_returns_none(tmp_path: Path):
    approved_path = tmp_path / "approved.json"
    approved_path.write_text("{truncated json", encoding="utf-8")

    svc = DashboardService(
        repo=_make_mock_repo(),
        vector_store=_make_mock_vector_store(),
        storage_service=_make_mock_storage(),
        review_queue_manager=ReviewQueueManager(queue_dir=tmp_path),
        stats_cache=DashboardStatsCache(),
    )
    stats = await svc.get_dashboard_stats()
    assert stats.crawler.review_queue_pending is None

    # Valid approved.json returns exact count
    approved_path.write_text('{"total_urls": 2, "urls": ["https://huce.edu.vn/a", "https://huce.edu.vn/b"]}', encoding="utf-8")
    svc.stats_cache.clear()
    stats_ok = await svc.get_dashboard_stats()
    assert stats_ok.crawler.review_queue_pending == 2


async def test_dashboard_single_flight_ttl_cache_prevents_stampede(tmp_path: Path):
    clock = FakeClock()
    cache = DashboardStatsCache(clock=clock)
    repo = _make_mock_repo()

    original_agg = repo.get_document_aggregates.return_value

    async def slow_doc_agg():
        await asyncio.sleep(0.02)
        return original_agg

    repo.get_document_aggregates.side_effect = slow_doc_agg

    svc = DashboardService(
        repo=repo,
        vector_store=_make_mock_vector_store(),
        storage_service=_make_mock_storage(),
        review_queue_manager=ReviewQueueManager(queue_dir=tmp_path),
        stats_cache=cache,
        stats_cache_ttl_seconds=15.0,
    )

    # 5 concurrent callers -> repository queried only ONCE
    await asyncio.gather(*(svc.get_dashboard_stats() for _ in range(5)))
    assert repo.get_document_aggregates.await_count == 1

    # Still cached within TTL
    clock.advance(10.0)
    await svc.get_dashboard_stats()
    assert repo.get_document_aggregates.await_count == 1

    # Expired after TTL -> recomputes once
    clock.advance(6.0)
    await svc.get_dashboard_stats()
    assert repo.get_document_aggregates.await_count == 2


async def test_dashboard_route_requires_admin(tmp_path: Path):
    svc = DashboardService(
        repo=_make_mock_repo(),
        vector_store=_make_mock_vector_store(),
        storage_service=_make_mock_storage(),
        review_queue_manager=ReviewQueueManager(queue_dir=tmp_path),
        stats_cache=DashboardStatsCache(),
    )
    app.dependency_overrides[get_dashboard_service] = lambda: svc

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Unauthenticated -> 401
        r_anon = await client.get("/api/v1/dashboard/stats")
        assert r_anon.status_code == 401

        # Non-admin -> 403
        regular = CurrentUser(
            id=uuid4(),
            username="student",
            email="student@huce.edu.vn",
            role=UserRole.USER,
            is_active=True,
        )
        app.dependency_overrides[get_current_user] = lambda: regular
        r_user = await client.get("/api/v1/dashboard/stats")
        assert r_user.status_code == 403

        # Admin -> 200 with additive + backward-compatible fields
        admin = CurrentUser(
            id=uuid4(),
            username="admin",
            email="admin@huce.edu.vn",
            role=UserRole.ADMIN,
            is_active=True,
        )
        app.dependency_overrides[get_current_user] = lambda: admin
        r_admin = await client.get("/api/v1/dashboard/stats")
        assert r_admin.status_code == 200
        data = r_admin.json()["data"]
        assert data["total_documents"] == 10
        assert data["indexed_documents"] == 6
        assert data["document_status_breakdown"]["failed"] == 1
        assert len(data["questions_per_day_7d"]) == 7
        assert data["feedback"]["satisfaction_rate"] is None


async def test_dashboard_health_single_flight_and_separate_ttl_from_stats(tmp_path: Path):
    clock = FakeClock()
    stats_cache = DashboardStatsCache(clock=clock)
    health_cache = DashboardHealthCache(clock=clock)
    repo = _make_mock_repo()

    probe_calls = 0

    def slow_minio_bucket_exists(name: str) -> bool:
        nonlocal probe_calls
        probe_calls += 1
        time.sleep(0.03)
        return True

    storage = _make_mock_storage()
    storage.client.bucket_exists.side_effect = slow_minio_bucket_exists

    svc = DashboardService(
        repo=repo,
        vector_store=_make_mock_vector_store(),
        storage_service=storage,
        review_queue_manager=ReviewQueueManager(queue_dir=tmp_path),
        stats_cache=stats_cache,
        health_cache=health_cache,
        stats_cache_ttl_seconds=15.0,
        health_cache_ttl_seconds=5.0,
    )

    # 5 concurrent callers share ONE in-flight probe run (no worker-thread pileup)
    await asyncio.gather(*(svc.get_dashboard_stats() for _ in range(5)))
    assert probe_calls == 1
    assert repo.get_document_aggregates.await_count == 1

    # After 6s: health TTL (5s) expired -> re-probes; stats TTL (15s) still fresh -> NOT re-queried
    clock.advance(6.0)
    await svc.get_dashboard_stats()
    assert probe_calls == 2
    assert repo.get_document_aggregates.await_count == 1


async def test_dashboard_partial_failure_returns_other_groups_and_skips_cache(tmp_path: Path):
    clock = FakeClock()
    stats_cache = DashboardStatsCache(clock=clock)
    repo = _make_mock_repo()
    repo.get_chat_and_feedback_aggregates.side_effect = RuntimeError("secret_chat_sql_error")

    svc = DashboardService(
        repo=repo,
        vector_store=_make_mock_vector_store(),
        storage_service=_make_mock_storage(),
        review_queue_manager=ReviewQueueManager(queue_dir=tmp_path),
        stats_cache=stats_cache,
        health_cache=DashboardHealthCache(clock=clock),
        stats_cache_ttl_seconds=15.0,
        stats_error_cache_ttl_seconds=3.0,
    )

    stats = await svc.get_dashboard_stats()
    assert stats.errors == ["chat"]
    assert stats.chat is None
    assert stats.feedback is None
    assert stats.questions_per_day_7d is None
    assert stats.total_documents == 10
    assert stats.document_status_breakdown is not None
    assert stats.crawler is not None
    assert stats.crawler.recent_sessions_7d == 3
    assert "secret_chat_sql_error" not in stats.model_dump_json()

    # Negative cache (3s): within 3s, failed snapshot is served without re-running queries
    clock.advance(1.5)
    await svc.get_dashboard_stats()
    assert repo.get_chat_and_feedback_aggregates.await_count == 1

    # After 3s negative TTL expires -> retries cleanly
    clock.advance(2.0)
    await svc.get_dashboard_stats()
    assert repo.get_chat_and_feedback_aggregates.await_count == 2
