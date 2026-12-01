"""Admin Dashboard business logic, concurrent health probes, and single-flight TTL stats cache.

NOTE: The stats TTL cache is **per process**. In multi-worker deployments, each worker
maintains its own short-lived cache window (`DASHBOARD_STATS_CACHE_TTL_SECONDS`).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from api.core.config import settings
from api.repositories.dashboard import DashboardRepository
from api.schemas.dashboard import (
    CategoryDocumentCount,
    ChatStats,
    CrawlerStats,
    DailyQuestionCount,
    DashboardStatsResponse,
    DocumentStatusBreakdown,
    FeedbackStats,
    ServiceHealthStatus,
    ServiceStatus,
)
from api.services.ai.fallback.cooldown_tracker import CooldownTracker, cooldown_tracker
from api.services.crawler.registry.review_queue import ReviewQueueManager
from api.services.rag.vector_store import QdrantVectorStore
from api.services.storage import StorageService

logger = logging.getLogger("huce_kms.services.dashboard")

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")

_AI_PROVIDER_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("gemini", "Google Gemini AI", "GEMINI_API_KEY", "your-gemini-api-key-here"),
    ("groq", "Groq AI", "GROQ_API_KEY", "your-groq-api-key-here"),
    ("openrouter", "OpenRouter AI", "OPENROUTER_API_KEY", "your-openrouter-api-key-here"),
)


@dataclass(frozen=True, slots=True)
class _CachedStatsSnapshot:
    total_documents: int
    total_chunks: int
    total_users: int
    active_users: int
    total_categories: int
    total_file_size_bytes: int
    indexed_documents: int
    document_status_breakdown: DocumentStatusBreakdown | None
    documents_by_category: list[CategoryDocumentCount] | None
    chat: ChatStats | None
    feedback: FeedbackStats | None
    crawler: CrawlerStats | None
    questions_per_day_7d: list[DailyQuestionCount] | None
    errors: list[str]


class DashboardStatsCache:
    """Per-process single-flight TTL cache for global dashboard statistics."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = asyncio.Lock()
        self._snapshot: _CachedStatsSnapshot | None = None
        self._expires_at: float = 0.0

    async def get_or_compute(
        self,
        ttl_seconds: float,
        compute: Callable[[], asyncio.Future[_CachedStatsSnapshot] | object],
        *,
        error_ttl_seconds: float = 0.0,
    ) -> _CachedStatsSnapshot:
        now = self._clock()
        if self._snapshot is not None and now < self._expires_at:
            return self._snapshot

        async with self._lock:
            now = self._clock()
            if self._snapshot is not None and now < self._expires_at:
                return self._snapshot
            snapshot = await compute()  # type: ignore[misc]
            effective_ttl = error_ttl_seconds if snapshot.errors else ttl_seconds
            if effective_ttl > 0:
                self._snapshot = snapshot
                self._expires_at = self._clock() + effective_ttl
            return snapshot

    def clear(self) -> None:
        self._snapshot = None
        self._expires_at = 0.0


class DashboardHealthCache:
    """Per-process single-flight short-TTL cache (<= 5s) for infrastructure health probes.

    Prevents repeated dashboard refreshes from piling up blocked worker threads while
    keeping health fresher than the 15s stats TTL cache.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = asyncio.Lock()
        self._statuses: list[ServiceStatus] | None = None
        self._expires_at: float = 0.0

    async def get_or_probe(
        self,
        ttl_seconds: float,
        probe: Callable[[], asyncio.Future[list[ServiceStatus]] | object],
    ) -> list[ServiceStatus]:
        now = self._clock()
        if ttl_seconds > 0 and self._statuses is not None and now < self._expires_at:
            return list(self._statuses)

        async with self._lock:
            now = self._clock()
            if ttl_seconds > 0 and self._statuses is not None and now < self._expires_at:
                return list(self._statuses)
            statuses = await probe()  # type: ignore[misc]
            if ttl_seconds > 0:
                self._statuses = list(statuses)
                self._expires_at = self._clock() + ttl_seconds
            return list(statuses)

    def clear(self) -> None:
        self._statuses = None
        self._expires_at = 0.0


_global_stats_cache = DashboardStatsCache()
_global_health_cache = DashboardHealthCache()


def clear_dashboard_stats_cache() -> None:
    """Clear process-wide dashboard stats and health caches (intended for tests)."""
    _global_stats_cache.clear()
    _global_health_cache.clear()


def compute_vn_date_windows(now_utc: datetime | None = None) -> tuple[date, date, datetime, datetime, datetime]:
    """Compute Asia/Ho_Chi_Minh calendar day bounds converted to UTC [start, end) ranges.

    Returns:
        (start_date_vn, end_date_vn, today_start_utc, week_start_utc, end_utc)
    """
    ref_utc = now_utc or datetime.now(UTC)
    now_vn = ref_utc.astimezone(VN_TZ)
    today_vn_start = now_vn.replace(hour=0, minute=0, second=0, microsecond=0)
    week_vn_start = today_vn_start - timedelta(days=6)
    tomorrow_vn_start = today_vn_start + timedelta(days=1)

    return (
        week_vn_start.date(),
        today_vn_start.date(),
        today_vn_start.astimezone(UTC),
        week_vn_start.astimezone(UTC),
        tomorrow_vn_start.astimezone(UTC),
    )


def _read_review_queue_pending_sync(manager: ReviewQueueManager) -> int | None:
    """Read pending review queue count off the event loop; return None on corrupt/unreadable JSON."""
    try:
        approved_file = manager.queue_dir / "approved.json"
        if not approved_file.exists():
            return 0
        urls = manager.load_approved_urls(approved_file)
        return len(urls)
    except Exception:
        logger.warning("Failed to read crawler review queue from %s", manager.queue_dir, exc_info=True)
        return None


def _zero_fill_daily_series(
    raw_rows: list[tuple[date, int]],
    start_date_local: date,
    end_date_local: date,
) -> list[DailyQuestionCount]:
    counts_by_day: dict[date, int] = {d: int(c) for d, c in raw_rows}
    series: list[DailyQuestionCount] = []
    cursor = start_date_local
    while cursor <= end_date_local:
        series.append(
            DailyQuestionCount(
                date=cursor.isoformat(),
                count=counts_by_day.get(cursor, 0),
            )
        )
        cursor += timedelta(days=1)
    return series


class DashboardService:
    """Orchestrates dashboard statistics, concurrent health probes, and read-only AI provider status."""

    def __init__(
        self,
        *,
        repo: DashboardRepository,
        vector_store: QdrantVectorStore,
        storage_service: StorageService,
        review_queue_manager: ReviewQueueManager | None = None,
        tracker: CooldownTracker = cooldown_tracker,
        stats_cache: DashboardStatsCache | None = None,
        health_cache: DashboardHealthCache | None = None,
        health_timeout_seconds: float | None = None,
        stats_cache_ttl_seconds: float | None = None,
        stats_error_cache_ttl_seconds: float | None = None,
        health_cache_ttl_seconds: float | None = None,
        now_provider: Callable[[], datetime] | None = None,
    ) -> None:
        self.repo = repo
        self.vector_store = vector_store
        self.storage_service = storage_service
        self.review_queue_manager = review_queue_manager or ReviewQueueManager()
        self.tracker = tracker
        self.stats_cache = stats_cache if stats_cache is not None else _global_stats_cache
        self.health_cache = health_cache if health_cache is not None else _global_health_cache
        self.health_timeout = (
            health_timeout_seconds
            if health_timeout_seconds is not None
            else float(settings.DASHBOARD_HEALTH_TIMEOUT_SECONDS)
        )
        self.stats_cache_ttl = (
            stats_cache_ttl_seconds
            if stats_cache_ttl_seconds is not None
            else float(settings.DASHBOARD_STATS_CACHE_TTL_SECONDS)
        )
        self.stats_error_cache_ttl = (
            stats_error_cache_ttl_seconds
            if stats_error_cache_ttl_seconds is not None
            else float(settings.DASHBOARD_STATS_ERROR_CACHE_TTL_SECONDS)
        )
        self.health_cache_ttl = (
            health_cache_ttl_seconds
            if health_cache_ttl_seconds is not None
            else min(5.0, float(settings.DASHBOARD_HEALTH_CACHE_TTL_SECONDS))
        )
        self._now_provider = now_provider or (lambda: datetime.now(UTC))

    async def _safe_rollback(self) -> None:
        session = getattr(self.repo, "session", None)
        rollback = getattr(session, "rollback", None)
        if callable(rollback):
            try:
                await rollback()
            except Exception:
                logger.debug("Ignoring rollback error after partial dashboard query failure", exc_info=True)

    async def _compute_stats_snapshot(self) -> _CachedStatsSnapshot:
        start_date_vn, end_date_vn, today_start_utc, week_start_utc, end_utc = compute_vn_date_windows(
            self._now_provider()
        )
        errors: list[str] = []

        # 1. Documents & category distribution
        total_documents = 0
        total_file_size_bytes = 0
        indexed_documents = 0
        doc_breakdown: DocumentStatusBreakdown | None = None
        docs_by_category: list[CategoryDocumentCount] | None = None
        try:
            doc_agg = await self.repo.get_document_aggregates()
            by_category_rows = await self.repo.get_documents_by_category()
            total_documents = doc_agg.total_documents
            total_file_size_bytes = doc_agg.total_file_size_bytes
            indexed_documents = doc_agg.indexed
            doc_breakdown = DocumentStatusBreakdown(
                uploaded=doc_agg.uploaded,
                pending=doc_agg.pending,
                processing=doc_agg.processing,
                indexed=doc_agg.indexed,
                failed=doc_agg.failed,
            )
            docs_by_category = [
                CategoryDocumentCount(
                    category_id=cat_id,
                    category_name=cat_name,
                    count=cnt,
                )
                for cat_id, cat_name, cnt in by_category_rows
            ]
        except Exception:
            logger.exception("Dashboard documents stats query failed")
            await self._safe_rollback()
            errors.append("documents")

        # 2. Users, categories, chunks, and total conversations
        total_users = 0
        active_users = 0
        total_categories = 0
        total_chunks = 0
        total_conversations = 0
        try:
            catalog_agg = await self.repo.get_user_and_catalog_counts()
            total_users = catalog_agg.total_users
            active_users = catalog_agg.active_users
            total_categories = catalog_agg.total_categories
            total_chunks = catalog_agg.total_chunks
            total_conversations = catalog_agg.total_conversations
        except Exception:
            logger.exception("Dashboard catalog stats query failed")
            await self._safe_rollback()
            errors.append("catalog")

        # 3. Chat usage, feedback, and 7-day question series
        chat_stats: ChatStats | None = None
        feedback_stats: FeedbackStats | None = None
        questions_series: list[DailyQuestionCount] | None = None
        try:
            chat_agg = await self.repo.get_chat_and_feedback_aggregates(
                today_start_utc=today_start_utc,
                week_start_utc=week_start_utc,
                end_utc=end_utc,
            )
            daily_rows = await self.repo.get_daily_question_series(
                start_date_local=start_date_vn,
                end_date_local=end_date_vn,
                week_start_utc=week_start_utc,
                end_utc=end_utc,
                timezone_name="Asia/Ho_Chi_Minh",
            )
            sample_size = chat_agg.likes + chat_agg.dislikes
            satisfaction_rate = round(chat_agg.likes / sample_size, 4) if sample_size > 0 else None
            chat_stats = ChatStats(
                total_conversations=total_conversations,
                questions_today=chat_agg.questions_today,
                questions_last_7_days=chat_agg.questions_last_7_days,
            )
            feedback_stats = FeedbackStats(
                likes=chat_agg.likes,
                dislikes=chat_agg.dislikes,
                sample_size=sample_size,
                satisfaction_rate=satisfaction_rate,
            )
            questions_series = _zero_fill_daily_series(daily_rows, start_date_vn, end_date_vn)
        except Exception:
            logger.exception("Dashboard chat/feedback stats query failed")
            await self._safe_rollback()
            errors.append("chat")

        # 4. Crawler sessions & file-based review queue
        crawler_stats: CrawlerStats | None = None
        try:
            crawler_agg = await self.repo.get_crawler_session_aggregates(week_start_utc=week_start_utc)
            try:
                review_queue_pending = await asyncio.wait_for(
                    asyncio.to_thread(_read_review_queue_pending_sync, self.review_queue_manager),
                    timeout=self.health_timeout,
                )
            except Exception:
                logger.warning("Timed out or failed reading crawler review queue", exc_info=True)
                review_queue_pending = None

            crawler_stats = CrawlerStats(
                recent_sessions_7d=crawler_agg.recent_sessions_7d,
                in_progress_sessions=crawler_agg.in_progress_sessions,
                failed_sessions=crawler_agg.failed_sessions,
                interrupted_sessions=crawler_agg.interrupted_sessions,
                review_queue_pending=review_queue_pending,
            )
        except Exception:
            logger.exception("Dashboard crawler stats query failed")
            await self._safe_rollback()
            errors.append("crawler")

        return _CachedStatsSnapshot(
            total_documents=total_documents,
            total_chunks=total_chunks,
            total_users=total_users,
            active_users=active_users,
            total_categories=total_categories,
            total_file_size_bytes=total_file_size_bytes,
            indexed_documents=indexed_documents,
            document_status_breakdown=doc_breakdown,
            documents_by_category=docs_by_category,
            chat=chat_stats,
            feedback=feedback_stats,
            crawler=crawler_stats,
            questions_per_day_7d=questions_series,
            errors=errors,
        )

    async def _probe_postgres(self) -> ServiceStatus:
        t0 = time.perf_counter()
        try:
            await asyncio.wait_for(self.repo.ping(), timeout=self.health_timeout)
            return ServiceStatus(
                name="PostgreSQL Database",
                status=ServiceHealthStatus.HEALTHY,
                latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                details="Cơ sở dữ liệu quan hệ",
            )
        except TimeoutError:
            logger.exception("PostgreSQL health probe timed out after %.1fs", self.health_timeout)
            return ServiceStatus(
                name="PostgreSQL Database",
                status=ServiceHealthStatus.DOWN,
                latency_ms=None,
                details="Không thể kết nối cơ sở dữ liệu (hết thời gian chờ).",
                error_code="POSTGRES_TIMEOUT",
            )
        except Exception:
            logger.exception("PostgreSQL health probe failed")
            return ServiceStatus(
                name="PostgreSQL Database",
                status=ServiceHealthStatus.DOWN,
                latency_ms=None,
                details="Không thể kết nối cơ sở dữ liệu.",
                error_code="POSTGRES_UNAVAILABLE",
            )

    async def _probe_qdrant(self) -> ServiceStatus:
        t0 = time.perf_counter()
        try:
            client = self.vector_store.get_client()
            await asyncio.wait_for(client.get_collections(), timeout=self.health_timeout)
            return ServiceStatus(
                name="Qdrant Vector DB",
                status=ServiceHealthStatus.HEALTHY,
                latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                details="Cơ sở dữ liệu vector RAG",
            )
        except TimeoutError:
            logger.exception("Qdrant health probe timed out after %.1fs", self.health_timeout)
            return ServiceStatus(
                name="Qdrant Vector DB",
                status=ServiceHealthStatus.DOWN,
                latency_ms=None,
                details="Dịch vụ vector không phản hồi (hết thời gian chờ).",
                error_code="QDRANT_TIMEOUT",
            )
        except Exception:
            logger.exception("Qdrant health probe failed")
            return ServiceStatus(
                name="Qdrant Vector DB",
                status=ServiceHealthStatus.DOWN,
                latency_ms=None,
                details="Dịch vụ vector tạm thời không khả dụng.",
                error_code="QDRANT_UNAVAILABLE",
            )

    async def _probe_minio(self) -> ServiceStatus:
        if self.storage_service.backend != "minio" or self.storage_service._minio_client is None:
            return ServiceStatus(
                name="MinIO Object Storage",
                status=ServiceHealthStatus.DEGRADED,
                latency_ms=None,
                details="Đang sử dụng bộ nhớ cục bộ (local fallback).",
                error_code="MINIO_LOCAL_FALLBACK",
            )

        t0 = time.perf_counter()
        try:
            bucket_ok = await asyncio.wait_for(
                asyncio.to_thread(
                    self.storage_service.health_client.bucket_exists,
                    self.storage_service.bucket_name,
                ),
                timeout=self.health_timeout,
            )
            latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            if bucket_ok:
                return ServiceStatus(
                    name="MinIO Object Storage",
                    status=ServiceHealthStatus.HEALTHY,
                    latency_ms=latency_ms,
                    details="Kho lưu trữ tệp tài liệu S3/MinIO",
                )
            return ServiceStatus(
                name="MinIO Object Storage",
                status=ServiceHealthStatus.DEGRADED,
                latency_ms=latency_ms,
                details="Kết nối được MinIO nhưng chưa có bucket lưu trữ.",
                error_code="MINIO_BUCKET_MISSING",
            )
        except TimeoutError:
            logger.exception("MinIO health probe timed out after %.1fs", self.health_timeout)
            return ServiceStatus(
                name="MinIO Object Storage",
                status=ServiceHealthStatus.DOWN,
                latency_ms=None,
                details="Dịch vụ lưu trữ MinIO không phản hồi (hết thời gian chờ).",
                error_code="MINIO_TIMEOUT",
            )
        except Exception:
            logger.exception("MinIO health probe failed")
            return ServiceStatus(
                name="MinIO Object Storage",
                status=ServiceHealthStatus.DOWN,
                latency_ms=None,
                details="Dịch vụ lưu trữ MinIO tạm thời không khả dụng.",
                error_code="MINIO_UNAVAILABLE",
            )

    def _inspect_ai_providers(self) -> list[ServiceStatus]:
        """Read-only inspection of configured AI providers and cooldown state (no LLM calls, no mutation)."""
        statuses: list[ServiceStatus] = []
        for key_name, display_name, env_attr, placeholder in _AI_PROVIDER_SPECS:
            api_key = getattr(settings, env_attr, None)
            configured = bool(api_key and api_key != placeholder)
            if not configured:
                statuses.append(
                    ServiceStatus(
                        name=display_name,
                        status=ServiceHealthStatus.DEGRADED,
                        latency_ms=None,
                        details="Chưa cấu hình API Key",
                        error_code="AI_PROVIDER_NOT_CONFIGURED",
                    )
                )
                continue

            cooldown_epoch = self.tracker.peek_cooldown_until(key_name)
            if cooldown_epoch is not None:
                cooldown_until = datetime.fromtimestamp(cooldown_epoch, tz=UTC)
                statuses.append(
                    ServiceStatus(
                        name=display_name,
                        status=ServiceHealthStatus.DEGRADED,
                        latency_ms=None,
                        details="Đang tạm nghỉ (cooldown) do lỗi hoặc giới hạn hạn mức.",
                        error_code="AI_PROVIDER_COOLDOWN",
                        cooldown_until=cooldown_until,
                    )
                )
            else:
                statuses.append(
                    ServiceStatus(
                        name=display_name,
                        status=ServiceHealthStatus.HEALTHY,
                        latency_ms=None,
                        details="Đã cấu hình và sẵn sàng",
                    )
                )
        return statuses

    async def _collect_service_health(self, req_start: float) -> list[ServiceStatus]:
        # Run external probes concurrently with return_exceptions=True so one failure cannot hang or crash others
        probe_names = ("PostgreSQL Database", "Qdrant Vector DB", "MinIO Object Storage")
        results = await asyncio.gather(
            self._probe_postgres(),
            self._probe_qdrant(),
            self._probe_minio(),
            return_exceptions=True,
        )

        probed_statuses: list[ServiceStatus] = []
        for name, res in zip(probe_names, results, strict=True):
            if isinstance(res, BaseException):
                logger.exception("Unexpected error probing %s", name, exc_info=res)
                probed_statuses.append(
                    ServiceStatus(
                        name=name,
                        status=ServiceHealthStatus.DOWN,
                        latency_ms=None,
                        details="Dịch vụ tạm thời không khả dụng.",
                        error_code="HEALTH_PROBE_ERROR",
                    )
                )
            else:
                probed_statuses.append(res)

        api_latency = round((time.perf_counter() - req_start) * 1000, 1)
        gateway_status = ServiceStatus(
            name="FastAPI Backend",
            status=ServiceHealthStatus.HEALTHY,
            latency_ms=api_latency,
            details="Cổng giao tiếp API hệ thống",
        )
        return [gateway_status, *probed_statuses, *self._inspect_ai_providers()]

    async def get_dashboard_stats(self) -> DashboardStatsResponse:
        req_start = time.perf_counter()

        snapshot = await self.stats_cache.get_or_compute(
            self.stats_cache_ttl,
            self._compute_stats_snapshot,
            error_ttl_seconds=self.stats_error_cache_ttl,
        )
        services = await self.health_cache.get_or_probe(
            self.health_cache_ttl,
            lambda: self._collect_service_health(req_start),
        )

        return DashboardStatsResponse(
            total_documents=snapshot.total_documents,
            total_chunks=snapshot.total_chunks,
            total_users=snapshot.total_users,
            active_users=snapshot.active_users,
            total_categories=snapshot.total_categories,
            total_file_size_bytes=snapshot.total_file_size_bytes,
            indexed_documents=snapshot.indexed_documents,
            services=services,
            document_status_breakdown=snapshot.document_status_breakdown,
            documents_by_category=snapshot.documents_by_category,
            chat=snapshot.chat,
            feedback=snapshot.feedback,
            crawler=snapshot.crawler,
            questions_per_day_7d=snapshot.questions_per_day_7d,
            errors=list(snapshot.errors),
        )
