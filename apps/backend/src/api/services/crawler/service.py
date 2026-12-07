"""Orchestration service for direct crawling, URL discovery, review queue, batch sessions, and media artifacts."""

import asyncio
import hashlib
import hmac
import json
import logging
import mimetypes
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse
from uuid import UUID, uuid4

import httpx
from sqlalchemy.exc import IntegrityError

from api.constants.enums import CrawlItemStatus, CrawlSessionStatus
from api.core.config import settings
from api.core.exceptions import (
    BadRequestException,
    ConflictException,
    EntityNotFoundException,
)
from api.repositories.crawl_queue_item import CrawlQueueItemRepository
from api.repositories.crawl_session import CrawlSessionRepository
from api.repositories.crawled_url import CrawledUrlRepository
from api.schemas.crawler import (
    ApproveQueueRequest,
    CrawlDirectRequest,
    DiscoverRequest,
    IngestSessionRequest,
    StartQueueRequest,
    StartQueueResponse,
)
from api.services.crawler.core.engine import CrawlerCoreEngine
from api.services.crawler.deduplicator import Deduplicator
from api.services.crawler.discovery.engine import DiscoveryEngine
from api.services.crawler.discovery.schemas import DiscoveryResult
from api.services.crawler.discovery.url_normalizer import UrlNormalizer
from api.services.crawler.exceptions import CrawlerException
from api.services.crawler.ingestion.adapter import CrawlIngestionAdapter
from api.services.crawler.ingestion.schemas import IngestItemResult
from api.services.crawler.registry.review_queue import ReviewQueueManager
from api.services.crawler.task_manager import (
    crawl_task_manager,
    run_background_crawl_session,
    start_background_ingestion,
)

logger = logging.getLogger("huce_kms.crawler.service")


class CrawlerService:
    """Business logic and orchestration layer for all crawler workflows."""

    MEDIA_URL_TTL_SECONDS = 1800

    def __init__(
        self,
        session_repo: CrawlSessionRepository | None = None,
        adapter: CrawlIngestionAdapter | None = None,
        base_data_dir: Path | None = None,
        queue_repo: CrawlQueueItemRepository | None = None,
        crawled_url_repo: CrawledUrlRepository | None = None,
    ):
        self.session_repo = session_repo
        self.queue_repo = queue_repo
        self.crawled_url_repo = crawled_url_repo
        self.adapter = adapter
        self.base_data_dir = base_data_dir or Path(settings.CRAWLER_DATA_DIR)

    def _require_queue_repo(self) -> CrawlQueueItemRepository:
        if self.queue_repo is None:
            raise BadRequestException(message="Database queue repository is not configured.")
        return self.queue_repo

    @staticmethod
    def _is_saved_document(status: Any, document_id: Any = None) -> bool:
        return status in ("uploaded", "indexed") or (status == "skipped" and bool(document_id))

    @classmethod
    def _has_saved_documents(cls, results: list[IngestItemResult]) -> bool:
        return any(cls._is_saved_document(result.status, result.document_id) for result in results)

    async def _ensure_legacy_queue_imported(self) -> None:
        """Import existing JSON queues once, before the database queue is first used."""
        queue_repo = self._require_queue_repo()
        if await queue_repo.has_items():
            return

        queue_dir = self.base_data_dir / "crawl-queue"
        if not queue_dir.exists():
            return

        for discovered_file in sorted(queue_dir.glob("discovered_*.json")):
            try:
                content = await asyncio.to_thread(discovered_file.read_text, encoding="utf-8")
                result = DiscoveryResult.model_validate_json(content)
            except (OSError, UnicodeError, ValueError) as exc:
                logger.warning("Skipping invalid legacy discovery queue '%s': %s", discovered_file, exc)
                continue
            await queue_repo.save_discovered_batch(
                batch_key=discovered_file.name,
                source_url=result.source_url,
                items=result.items,
            )

        approved_file = queue_dir / "approved.json"
        if approved_file.exists():
            manager = ReviewQueueManager(queue_dir=queue_dir)
            try:
                approved_urls = await asyncio.to_thread(manager.load_approved_urls, approved_file)
            except (OSError, ValueError) as exc:
                logger.warning("Could not import legacy approved queue '%s': %s", approved_file, exc)
            else:
                await queue_repo.save_legacy_approved_urls(approved_urls)
                await queue_repo.approve_urls(approved_urls)

    @staticmethod
    def _format_status(value: Any, enum_cls: type[CrawlSessionStatus] | type[CrawlItemStatus]) -> str:
        if isinstance(value, int):
            return enum_cls(value).name_str
        if hasattr(value, "name_str"):
            return str(value.name_str)
        if hasattr(value, "name"):
            return str(value.name).lower()
        return str(value).lower()

    @classmethod
    def _serialize_session(cls, db_session: Any) -> dict[str, Any]:
        crawl_options = getattr(db_session, "crawl_options", None)
        return {
            "session_id": db_session.session_id_str,
            "status": cls._format_status(db_session.status, CrawlSessionStatus),
            "resumable": cls._session_is_resumable(db_session),
            "background_ingest_supported": True,
            "total_urls": db_session.total_urls,
            "completed_urls": db_session.completed_urls,
            "successful": db_session.successful,
            "failed": db_session.failed,
            "duration_seconds": db_session.duration_seconds,
            "source_domain": db_session.source_domain,
            "category_id": (
                crawl_options.get("category_id")
                if isinstance(crawl_options, dict)
                else None
            ),
            "started_at": db_session.started_at.isoformat() if db_session.started_at else None,
            "completed_at": db_session.completed_at.isoformat() if db_session.completed_at else None,
            "error_message": db_session.error_message,
            "crawl_source_id": (
                str(db_session.crawl_source_id) if db_session.crawl_source_id else None
            ),
            "resumed_from_id": str(db_session.resumed_from_id) if db_session.resumed_from_id else None,
            "ingestion_status": getattr(db_session, "ingestion_status", "not_requested"),
            "ingestion_started_at": (
                db_session.ingestion_started_at.isoformat()
                if getattr(db_session, "ingestion_started_at", None)
                else None
            ),
            "ingestion_completed_at": (
                db_session.ingestion_completed_at.isoformat()
                if getattr(db_session, "ingestion_completed_at", None)
                else None
            ),
            "ingestion_error": getattr(db_session, "ingestion_error", None),
        }

    @staticmethod
    def _remaining_urls_for_session(db_session: Any) -> list[str]:
        try:
            session_status = CrawlSessionStatus(db_session.status)
        except (TypeError, ValueError):
            return []
        if session_status not in (
            CrawlSessionStatus.COMPLETED,
            CrawlSessionStatus.FAILED,
            CrawlSessionStatus.CANCELLED,
            CrawlSessionStatus.INTERRUPTED,
        ):
            return []

        options = getattr(db_session, "crawl_options", None)
        urls = options.get("urls") if isinstance(options, dict) else None
        if not isinstance(urls, list) or not urls:
            return []

        terminal_item_statuses = {
            CrawlItemStatus.SUCCESS,
            CrawlItemStatus.PARTIAL,
            CrawlItemStatus.SKIPPED,
        }
        completed_urls: set[str] = set()
        for item in getattr(db_session, "items", None) or []:
            try:
                item_status = CrawlItemStatus(item.status)
            except (TypeError, ValueError):
                continue
            if item_status in terminal_item_statuses:
                completed_urls.add(item.url)
        return [url for url in urls if isinstance(url, str) and url not in completed_urls]

    @classmethod
    def _session_is_resumable(cls, db_session: Any) -> bool:
        return bool(cls._remaining_urls_for_session(db_session))

    def _launch_background_crawl(
        self,
        *,
        session_id: str,
        urls: list[str],
        db_session: Any,
        max_concurrency: int,
        auto_ingest: bool,
        auto_publish: bool,
        category_id: UUID | None,
        clear_queue: bool,
        created_by_id: UUID | None,
        source_domain: str | None,
        crawl_source_id: UUID | None = None,
    ) -> None:
        task = asyncio.create_task(
            run_background_crawl_session(
                session_id=session_id,
                urls=urls,
                max_concurrency=max_concurrency,
                auto_ingest=auto_ingest,
                auto_publish=auto_publish,
                category_id=category_id,
                clear_queue=clear_queue,
                created_by_id=created_by_id,
                source_domain=source_domain,
                session_uuid=db_session.id,
                crawl_source_id=crawl_source_id,
            )
        )
        crawl_task_manager.register(session_id, task)

    @classmethod
    def _compute_media_signature(
        cls,
        page_hash: str,
        media_type: str,
        filename: str,
        exp: int,
    ) -> str:
        safe_hash = Path(page_hash).name
        safe_media = Path(media_type).name
        safe_name = Path(filename).name
        payload = f"crawler_media:{safe_hash}/{safe_media}/{safe_name}:{exp}".encode()
        return hmac.new(
            settings.SECRET_KEY.encode("utf-8"),
            payload,
            hashlib.sha256,
        ).hexdigest()

    @classmethod
    def sign_media_url(
        cls,
        page_hash: str,
        media_type: str,
        filename: str,
        expires_at: int | None = None,
    ) -> str:
        """Build a short-lived HMAC-signed URL for previewing crawled media in browser tags."""
        safe_hash = Path(page_hash).name
        safe_media = Path(media_type).name
        safe_name = Path(filename).name
        exp = expires_at if expires_at is not None else int(time.time()) + cls.MEDIA_URL_TTL_SECONDS
        sig = cls._compute_media_signature(safe_hash, safe_media, safe_name, exp)
        return f"/api/v1/crawler/media/{safe_hash}/{safe_media}/{quote(safe_name)}?exp={exp}&sig={sig}"

    @classmethod
    def verify_media_signature(
        cls,
        page_hash: str,
        media_type: str,
        filename: str,
        exp: int | None,
        sig: str | None,
        now: int | None = None,
    ) -> bool:
        """Verify HMAC signature and expiry for a crawled media URL."""
        if exp is None or not sig:
            return False
        now_ts = now if now is not None else int(time.time())
        if exp < now_ts:
            return False
        expected = cls._compute_media_signature(page_hash, media_type, filename, exp)
        return hmac.compare_digest(expected, sig)

    @staticmethod
    def enrich_item_with_artifacts(page_hash: str | None, base_data_dir: Path) -> dict[str, Any]:
        """Inspect the page artifact directory for PDFs, images, content, and ingestion state."""
        pdf_list: list[dict[str, Any]] = []
        img_list: list[dict[str, Any]] = []
        markdown_content = ""
        is_meaningful = True
        has_ocr = False
        is_ingested = False
        ingested_at = None

        if page_hash:
            safe_hash = Path(page_hash).name
            art_dir = base_data_dir / "pages" / safe_hash
            if art_dir.exists() and art_dir.is_dir():
                ingest_file = art_dir / "ingestion.json"
                if ingest_file.exists():
                    try:
                        with open(ingest_file, "r", encoding="utf-8") as f:
                            ing_data = json.load(f)
                            if isinstance(ing_data, dict):
                                ingested_at = ing_data.get("ingested_at")
                                documents = ing_data.get("documents", [])
                                if isinstance(documents, list):
                                    is_ingested = any(
                                        isinstance(document, dict)
                                        and CrawlerService._is_saved_document(
                                            document.get("status"),
                                            document.get("document_id"),
                                        )
                                        for document in documents
                                    )
                                else:
                                    logger.warning(
                                        "Ignoring malformed document results in ingestion metadata '%s'.",
                                        ingest_file,
                                    )
                            else:
                                logger.warning("Ignoring malformed ingestion metadata '%s'.", ingest_file)
                    except (OSError, json.JSONDecodeError) as exc:
                        logger.warning("Could not read ingestion metadata '%s': %s", ingest_file, exc)

                pdfs_dir = art_dir / "pdfs"
                if pdfs_dir.exists() and pdfs_dir.is_dir():
                    for p in sorted(pdfs_dir.glob("*")):
                        if p.is_file():
                            pdf_list.append({
                                "name": p.name,
                                "size": p.stat().st_size,
                                "url": CrawlerService.sign_media_url(safe_hash, "pdfs", p.name),
                            })

                imgs_dir = art_dir / "images"
                if imgs_dir.exists() and imgs_dir.is_dir():
                    for img in sorted(imgs_dir.glob("*")):
                        if img.is_file():
                            img_list.append({
                                "name": img.name,
                                "size": img.stat().st_size,
                                "url": CrawlerService.sign_media_url(safe_hash, "images", img.name),
                                "is_scan": CrawlIngestionAdapter.is_scanned_document_image(img),
                            })

                content_file = art_dir / "content.md"
                if content_file.exists():
                    try:
                        markdown_content = content_file.read_text(encoding="utf-8")
                    except (OSError, UnicodeError) as exc:
                        logger.warning("Could not read crawled content '%s': %s", content_file, exc)
                        markdown_content = ""

                is_meaningful = CrawlIngestionAdapter.is_meaningful_markdown(markdown_content)
                has_ocr = "## Nội dung trích xuất từ văn bản đính kèm" in markdown_content

        return {
            "pdf_count": len(pdf_list),
            "image_count": len(img_list),
            "pdfs": pdf_list,
            "images": img_list,
            "markdown_content": markdown_content,
            "markdown_length": len(markdown_content),
            "is_meaningful_markdown": is_meaningful,
            "has_ocr": has_ocr,
            "is_ingested": is_ingested,
            "ingested_at": ingested_at,
        }

    async def crawl_direct_url(
        self,
        payload: CrawlDirectRequest,
        created_by_id: UUID,
    ) -> dict[str, Any]:
        engine = CrawlerCoreEngine(base_data_dir=self.base_data_dir)
        conditional_headers = None
        if self.crawled_url_repo is not None:
            conditional_headers = await self.crawled_url_repo.get_conditional_headers(payload.url)
            await self.crawled_url_repo.session.commit()
        try:
            result = await engine.crawl_url(payload.url, conditional_headers=conditional_headers)
        except Exception as e:
            raise BadRequestException(message=f"Crawl failed for '{payload.url}': {e!s}") from e

        if self.crawled_url_repo is not None:
            if result.not_modified:
                await self.crawled_url_repo.record_not_modified(
                    url=result.url,
                    final_url=result.final_url or result.url,
                    etag=result.etag,
                    last_modified=result.last_modified,
                    status_code=result.http_status or 304,
                )
            elif result.content_hash and result.page_hash and result.final_url:
                await self.crawled_url_repo.record_success(
                    url=result.url,
                    final_url=result.final_url,
                    etag=result.etag,
                    last_modified=result.last_modified,
                    content_hash=result.content_hash,
                    page_hash=result.page_hash,
                    status_code=result.http_status or 200,
                )

        content_len = 0
        if result.markdown_path and result.markdown_path.exists():
            try:
                content_len = result.markdown_path.stat().st_size
            except OSError as exc:
                logger.warning("Could not inspect crawled content '%s': %s", result.markdown_path, exc)
                content_len = 0

        status_val = getattr(result.status, "value", str(result.status))
        error_msg = "; ".join(result.errors) if result.errors else None

        response_data: dict[str, Any] = {
            "url": result.url,
            "status": status_val,
            "title": result.title,
            "page_hash": result.page_hash,
            "content_length": content_len,
            "media_count": result.pdf_count + result.image_count,
            "page_dir": str(result.artifact_dir) if result.artifact_dir else None,
            "error_message": error_msg,
            "ingested": False,
            "published": False,
            "not_modified": result.not_modified,
        }

        artifact_summary = await asyncio.to_thread(
            self.enrich_item_with_artifacts,
            result.page_hash,
            self.base_data_dir,
        )
        response_data.update(
            {
                "markdown_content": artifact_summary["markdown_content"],
                "is_meaningful_markdown": artifact_summary["is_meaningful_markdown"],
                "pdf_count": artifact_summary["pdf_count"],
                "image_count": artifact_summary["image_count"],
                "pdfs": artifact_summary["pdfs"],
                "images": artifact_summary["images"],
            }
        )

        if payload.auto_ingest and result.artifact_dir and self.adapter is not None:
            ingest_results = await self.adapter.ingest_page(
                page_dir=result.artifact_dir,
                category_id=payload.category_id,
                auto_publish=payload.auto_publish,
                created_by_id=created_by_id,
            )
            response_data["ingested"] = self._has_saved_documents(ingest_results)
            response_data["published"] = any(item.status == "indexed" for item in ingest_results)
            response_data["ingest_results"] = [r.model_dump() for r in ingest_results]

        return response_data

    async def discover_urls(self, payload: DiscoverRequest) -> dict[str, Any]:
        discovery_engine = DiscoveryEngine()
        try:
            result = await discovery_engine.discover(payload.url, max_items=payload.max_items)
        except Exception as e:
            raise BadRequestException(message=f"Discovery failed for '{payload.url}': {e!s}") from e

        queue_repo = self._require_queue_repo()
        await self._ensure_legacy_queue_imported()
        batch_key = f"discovered_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:8]}.json"
        await queue_repo.save_discovered_batch(
            batch_key=batch_key,
            source_url=result.source_url,
            items=result.items,
        )

        return {
            "source_url": result.source_url,
            "source_type": getattr(result.source_type, "value", str(result.source_type)),
            "total_discovered": result.total_discovered,
            "items": [item.model_dump() for item in result.items],
            "queue_file": batch_key,
        }

    async def get_queue(self) -> dict[str, Any]:
        await self._ensure_legacy_queue_imported()
        queue_repo = self._require_queue_repo()
        discovered_files = await queue_repo.get_batch_summaries(limit=10)
        approved_urls = await queue_repo.get_approved_urls()
        return {
            "discovered_files": discovered_files,
            "approved_total": len(approved_urls),
            "approved_urls": approved_urls,
        }

    async def approve_queue_urls(self, payload: ApproveQueueRequest) -> dict[str, Any]:
        await self._ensure_legacy_queue_imported()
        approved = await self._require_queue_repo().approve_items(
            batch_key=Path(payload.queue_file).name if payload.queue_file else None,
            approved_urls=payload.approved_urls,
            approve_all=payload.approve_all,
        )
        return {
            "approved_file": "approved.json",
            "total_approved": len(approved),
            "urls": approved,
        }

    async def start_crawling_queue(
        self,
        payload: StartQueueRequest,
        created_by_id: UUID,
    ) -> StartQueueResponse:
        if self.session_repo is None:
            raise BadRequestException(message="Session repository is not configured.")

        active_in_mem = crawl_task_manager.get_active_session_id()
        active_in_db = await self.session_repo.get_active_session()
        if active_in_mem or active_in_db:
            running_id = active_in_mem or (active_in_db.session_id_str if active_in_db else "unknown")
            raise ConflictException(
                message=f"Phiên thu thập '{running_id}' đang diễn ra. Vui lòng đợi phiên hiện tại kết thúc hoặc bấm hủy."
            )

        await self._ensure_legacy_queue_imported()
        urls = await self._require_queue_repo().get_approved_urls()
        if not urls:
            raise BadRequestException(message="Hàng đợi duyệt hiện không có liên kết nào để thu thập.")
        if len(urls) > settings.CRAWLER_MAX_URLS_PER_SESSION:
            raise BadRequestException(
                message=(
                    f"Hàng đợi có {len(urls)} liên kết; giới hạn mỗi phiên là "
                    f"{settings.CRAWLER_MAX_URLS_PER_SESSION}."
                )
            )

        now_utc = datetime.now(UTC)
        session_id = f"batch_{now_utc.strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:8]}"
        source_domain = None
        try:
            source_domain = urlparse(urls[0]).netloc
        except ValueError as exc:
            logger.warning("Could not parse source URL '%s': %s", urls[0], exc)

        try:
            db_session = await self.session_repo.create_session(
                session_id_str=session_id,
                total_urls=len(urls),
                source_domain=source_domain,
                started_at=now_utc,
                crawl_options={
                    "urls": urls,
                    "max_concurrency": payload.max_concurrency,
                    "auto_ingest": payload.auto_ingest,
                    "auto_publish": payload.auto_publish,
                    "category_id": str(payload.category_id) if payload.category_id else None,
                    "clear_queue": payload.clear_queue,
                },
            )
        except IntegrityError as exc:
            raise ConflictException(
                message="Một phiên crawl khác vừa được khởi chạy. Vui lòng tải lại hàng đợi."
            ) from exc

        self._launch_background_crawl(
            session_id=session_id,
            urls=urls,
            db_session=db_session,
            max_concurrency=payload.max_concurrency,
            auto_ingest=payload.auto_ingest,
            auto_publish=payload.auto_publish,
            category_id=payload.category_id,
            clear_queue=payload.clear_queue,
            created_by_id=created_by_id,
            source_domain=source_domain,
        )

        return StartQueueResponse(
            session_id=session_id,
            status="in_progress",
            total_urls=len(urls),
            message="Phiên thu thập đã được khởi chạy ngầm thành công. Bạn có thể theo dõi tiến độ theo thời gian thực.",
        )

    async def start_scheduled_crawl(
        self,
        *,
        source_id: UUID,
        source_url: str,
        crawl_depth: int,
    ) -> StartQueueResponse | None:
        """Discover up to crawl_depth levels and start without touching the review queue.

        Depth 1 discovers links from the configured source page. Each additional
        level discovers links from pages found at the preceding level.
        """
        if self.session_repo is None:
            raise BadRequestException(message="Session repository is not configured.")
        if not 1 <= crawl_depth <= 5:
            raise BadRequestException(message="Crawl depth must be between 1 and 5.")

        active_in_mem = crawl_task_manager.get_active_session_id()
        active_in_db = await self.session_repo.get_active_session()
        if active_in_mem or active_in_db:
            running_id = active_in_mem or (
                active_in_db.session_id_str if active_in_db else "unknown"
            )
            raise ConflictException(
                message=f"Crawl session '{running_id}' is already active."
            )

        await self.session_repo.session.commit()
        max_urls = settings.CRAWLER_MAX_URLS_PER_SESSION
        source_normalizer = UrlNormalizer()
        source_normalized = source_normalizer.normalize(source_url)
        if source_normalized is None:
            raise BadRequestException(message="Managed crawl source URL is not allowed.")

        discovery = DiscoveryEngine()
        urls: list[str] = []
        seen = {source_normalized}
        frontier = [source_normalized]
        try:
            for depth in range(crawl_depth):
                next_frontier: list[str] = []
                for page_url in frontier:
                    remaining = max_urls - len(urls)
                    if remaining <= 0:
                        break
                    try:
                        result = await discovery.discover(page_url, max_items=remaining)
                    except (CrawlerException, httpx.HTTPError, ValueError) as exc:
                        if depth == 0:
                            raise
                        logger.warning(
                            "Skipping child discovery failure at depth %d for '%s': %s",
                            depth,
                            page_url,
                            exc,
                        )
                        continue
                    for item in result.items:
                        normalized = discovery.normalizer.normalize(item.url)
                        if normalized is None or normalized in seen:
                            continue
                        seen.add(normalized)
                        urls.append(normalized)
                        next_frontier.append(normalized)
                        if len(urls) >= max_urls:
                            break
                    if len(urls) >= max_urls:
                        break
                frontier = next_frontier
                if not frontier or len(urls) >= max_urls:
                    break
        finally:
            await discovery.aclose()

        if not urls:
            return None

        now_utc = datetime.now(UTC)
        session_id = f"source_{now_utc.strftime('%Y%m%d%H%M%S')}_{source_id.hex[:8]}"
        try:
            db_session = await self.session_repo.create_session(
                session_id_str=session_id,
                total_urls=len(urls),
                source_domain=urlparse(source_normalized).netloc,
                started_at=now_utc,
                crawl_options={
                    "urls": urls,
                    "crawl_depth": crawl_depth,
                    "source_url": source_normalized,
                    "clear_queue": False,
                },
                crawl_source_id=source_id,
            )
        except IntegrityError as exc:
            raise ConflictException(
                message="Another crawl session is active; scheduled dispatch will retry."
            ) from exc

        self._launch_background_crawl(
            session_id=session_id,
            urls=urls,
            db_session=db_session,
            max_concurrency=2,
            auto_ingest=False,
            auto_publish=False,
            category_id=None,
            clear_queue=False,
            created_by_id=None,
            source_domain=urlparse(source_normalized).netloc,
            crawl_source_id=source_id,
        )
        return StartQueueResponse(
            session_id=session_id,
            status="in_progress",
            total_urls=len(urls),
            message=f"Scheduled crawl started for {len(urls)} URLs.",
        )

    async def resume_crawling_session(
        self,
        session_id: str,
        created_by_id: UUID,
    ) -> StartQueueResponse:
        if self.session_repo is None:
            raise BadRequestException(message="Session repository is not configured.")

        active_in_mem = crawl_task_manager.get_active_session_id()
        active_in_db = await self.session_repo.get_active_session()
        if active_in_mem or active_in_db:
            running_id = active_in_mem or (active_in_db.session_id_str if active_in_db else "unknown")
            raise ConflictException(
                message=f"Phiên thu thập '{running_id}' đang diễn ra. Vui lòng đợi phiên hiện tại kết thúc."
            )

        safe_session_id = Path(session_id).name
        previous = await self.session_repo.get_by_session_id_str(safe_session_id, load_items=True)
        if previous is None:
            raise EntityNotFoundException(message=f"Phiên thu thập '{safe_session_id}' không tồn tại.")
        remaining_urls = self._remaining_urls_for_session(previous)
        if not remaining_urls:
            raise ConflictException(message="Phiên này không còn URL nào cần tiếp tục hoặc thiếu dữ liệu resume.")

        options = previous.crawl_options
        try:
            category_value = options.get("category_id")
            category_id = UUID(category_value) if category_value else None
        except (TypeError, ValueError) as exc:
            raise BadRequestException(message="Dữ liệu danh mục của phiên không hợp lệ.") from exc

        max_concurrency = int(options.get("max_concurrency") or 2)
        auto_ingest = bool(options.get("auto_ingest", False))
        auto_publish = bool(options.get("auto_publish", False))
        source_domain = previous.source_domain
        now_utc = datetime.now(UTC)
        resumed_session_id = f"resume_{now_utc.strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:8]}"
        resumed_options = {
            **options,
            "urls": remaining_urls,
            "clear_queue": False,
        }

        try:
            db_session = await self.session_repo.create_session(
                session_id_str=resumed_session_id,
                total_urls=len(remaining_urls),
                source_domain=source_domain,
                started_at=now_utc,
                crawl_options=resumed_options,
                resumed_from_id=previous.id,
                crawl_source_id=previous.crawl_source_id,
            )
        except IntegrityError as exc:
            raise ConflictException(message="Không thể tạo phiên tiếp tục. Vui lòng thử lại.") from exc

        self._launch_background_crawl(
            session_id=resumed_session_id,
            urls=remaining_urls,
            db_session=db_session,
            max_concurrency=max_concurrency,
            auto_ingest=auto_ingest,
            auto_publish=auto_publish,
            category_id=category_id,
            clear_queue=False,
            created_by_id=created_by_id,
            source_domain=source_domain,
            crawl_source_id=previous.crawl_source_id,
        )
        return StartQueueResponse(
            session_id=resumed_session_id,
            status="in_progress",
            total_urls=len(remaining_urls),
            message=f"Đã tiếp tục {len(remaining_urls)} liên kết chưa hoàn tất trong phiên mới.",
        )

    async def start_background_session_ingestion(
        self,
        session_id: str,
        category_id: UUID | None,
        auto_publish: bool,
        created_by_id: UUID,
    ) -> dict[str, str]:
        if self.session_repo is None:
            raise BadRequestException(message="Session repository is not configured.")

        safe_session_id = Path(session_id).name
        db_session = await self.session_repo.get_by_session_id_str(safe_session_id, load_items=False)
        if db_session is None:
            raise EntityNotFoundException(message=f"Phiên thu thập '{safe_session_id}' không tồn tại.")
        if db_session.status in (CrawlSessionStatus.PENDING, CrawlSessionStatus.IN_PROGRESS):
            raise ConflictException(message="Không thể lưu kho khi phiên thu thập vẫn đang chạy.")
        session_dir = self.base_data_dir / "sessions" / safe_session_id
        if not session_dir.is_dir():
            raise EntityNotFoundException(message=f"Không tìm thấy dữ liệu của phiên '{safe_session_id}'.")

        started = await start_background_ingestion(
            session_id=safe_session_id,
            category_id=category_id,
            auto_publish=auto_publish,
            created_by_id=created_by_id,
        )
        if not started:
            raise ConflictException(message="Tác vụ lưu kho của phiên này đang chạy.")
        return {"session_id": safe_session_id, "ingestion_status": "in_progress"}

    async def clear_queue(self) -> dict[str, Any]:
        await self._ensure_legacy_queue_imported()
        await self._require_queue_repo().clear_approved_items()
        return {"approved_total": 0, "approved_urls": []}

    async def remove_queue_item(self, url: str) -> dict[str, Any]:
        await self._ensure_legacy_queue_imported()
        updated = await self._require_queue_repo().remove_approved_url(url)
        return {"approved_total": len(updated), "approved_urls": updated}

    async def ingest_artifacts(
        self,
        payload: IngestSessionRequest,
        created_by_id: UUID,
    ) -> tuple[str, dict[str, Any]]:
        if self.adapter is None:
            raise BadRequestException(message="Crawler ingestion adapter is not configured.")

        if payload.selected_media is not None and not payload.page_hash:
            raise BadRequestException(
                message="Chỉ có thể chọn tệp đính kèm khi lưu một bài crawl riêng lẻ."
            )

        if payload.page_hash:
            safe_hash = Path(payload.page_hash).name
            page_dir = self.base_data_dir / "pages" / safe_hash
            if not page_dir.exists():
                raise EntityNotFoundException(message=f"Page directory for hash '{safe_hash}' not found.")
            results = await self.adapter.ingest_page(
                page_dir=page_dir,
                category_id=payload.category_id,
                auto_publish=payload.auto_publish,
                created_by_id=created_by_id,
                selected_media=(
                    {(media.kind, media.file_name) for media in payload.selected_media}
                    if payload.selected_media is not None
                    else None
                ),
            )
            return (
                f"Ingested {len(results)} documents from page.",
                {
                    "results": [r.model_dump() for r in results],
                    "ingested": self._has_saved_documents(results),
                    "published": any(result.status == "indexed" for result in results),
                },
            )

        if payload.session_id:
            safe_session_id = Path(payload.session_id).name
            session_dir = self.base_data_dir / "sessions" / safe_session_id
            if not session_dir.exists():
                raise EntityNotFoundException(message=f"Session '{safe_session_id}' not found.")
            summary = await self.adapter.ingest_session(
                session_dir=session_dir,
                category_id=payload.category_id,
                auto_publish=payload.auto_publish,
                created_by_id=created_by_id,
            )
            return (
                f"Session ingestion completed: {summary.successful} succeeded, {summary.failed} failed.",
                summary.model_dump(),
            )

        raise BadRequestException(message="Must provide either 'session_id' or 'page_hash'.")

    async def cancel_session(self, session_id: str) -> tuple[str, str, dict[str, Any]]:
        safe_session_id = Path(session_id).name
        if crawl_task_manager.cancel(safe_session_id):
            return (
                "SESSION_CANCELLED",
                f"Đã gửi tín hiệu hủy phiên thu thập '{safe_session_id}'.",
                {"session_id": safe_session_id, "status": "cancelled"},
            )

        db_session = (
            await self.session_repo.get_by_session_id_str(safe_session_id, load_items=False)
            if self.session_repo is not None
            else None
        )
        if db_session and db_session.status in (CrawlSessionStatus.PENDING, CrawlSessionStatus.IN_PROGRESS):
            assert self.session_repo is not None
            await self.session_repo.complete_session(
                session_id_str=safe_session_id,
                status=CrawlSessionStatus.CANCELLED,
                duration_seconds=db_session.duration_seconds or 0.0,
                error_message="Phiên đã bị hủy bởi quản trị viên.",
            )
            return (
                "SESSION_CANCELLED",
                f"Đã cập nhật trạng thái hủy cho phiên '{safe_session_id}'.",
                {"session_id": safe_session_id, "status": "cancelled"},
            )

        current_status = (
            self._format_status(db_session.status, CrawlSessionStatus) if db_session else "unknown"
        )
        return (
            "SESSION_NOT_ACTIVE",
            f"Phiên '{safe_session_id}' không đang chạy hoặc đã kết thúc.",
            {"session_id": safe_session_id, "status": current_status},
        )

    async def list_sessions(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        if self.session_repo is not None:
            db_sessions = await self.session_repo.list_sessions(limit=50)
            for s in db_sessions:
                seen_ids.add(s.session_id_str)
                results.append(self._serialize_session(s))

        sessions_dir = self.base_data_dir / "sessions"
        if sessions_dir.exists():
            for s_path in sorted(
                sessions_dir.glob("*/session.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[:20]:
                sid = s_path.parent.name
                if sid in seen_ids:
                    continue
                try:
                    legacy_data = json.loads(await asyncio.to_thread(s_path.read_text, encoding="utf-8"))
                    if not isinstance(legacy_data, dict):
                        logger.warning("Ignoring malformed crawl session file '%s'.", s_path)
                        continue
                    if not legacy_data.get("session_id"):
                        legacy_data["session_id"] = sid
                    results.append(legacy_data)
                    seen_ids.add(sid)
                except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                    logger.warning("Could not read crawl session file '%s': %s", s_path, exc)
                    continue

        return results

    async def get_session_details(self, session_id: str) -> tuple[str, dict[str, Any]]:
        safe_session_id = Path(session_id).name

        db_session = (
            await self.session_repo.get_by_session_id_str(safe_session_id, load_items=True)
            if self.session_repo is not None
            else None
        )
        if db_session:
            session_data = self._serialize_session(db_session)
            detailed_items = []
            for item in db_session.items:
                item_hash = item.page_hash or Deduplicator.hash_url(item.url)
                enriched = await asyncio.to_thread(
                    self.enrich_item_with_artifacts,
                    item_hash,
                    self.base_data_dir,
                )
                detailed_items.append({
                    "url": item.url,
                    "title": item.title or "",
                    "status": self._format_status(item.status, CrawlItemStatus),
                    "page_hash": item_hash or "",
                    "duration_seconds": item.duration_seconds,
                    "pdf_count": enriched["pdf_count"],
                    "image_count": enriched["image_count"],
                    "pdfs": enriched["pdfs"],
                    "images": enriched["images"],
                    "markdown_content": enriched["markdown_content"],
                    "markdown_length": enriched["markdown_length"],
                    "is_meaningful_markdown": enriched["is_meaningful_markdown"],
                    "has_ocr": enriched["has_ocr"],
                    "is_ingested": item.is_ingested or enriched["is_ingested"],
                    "ingested_at": (
                        item.ingested_at.isoformat()
                        if item.ingested_at
                        else (enriched["ingested_at"] if isinstance(enriched["ingested_at"], str) else None)
                    ),
                    "errors": item.errors or [],
                })
            return safe_session_id, {"session": session_data, "items": detailed_items}

        session_dir = self.base_data_dir / "sessions" / safe_session_id
        if not session_dir.exists():
            raise EntityNotFoundException(message=f"Phiên thu thập '{safe_session_id}' không tồn tại.")

        session_data: dict[str, Any] = {"session_id": safe_session_id}
        session_info_path = session_dir / "session.json"
        if session_info_path.exists():
            try:
                loaded_session_data = json.loads(
                    await asyncio.to_thread(session_info_path.read_text, encoding="utf-8")
                )
                if isinstance(loaded_session_data, dict):
                    session_data = loaded_session_data
                else:
                    logger.warning("Ignoring malformed crawl session file '%s'.", session_info_path)
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                logger.warning("Could not read crawl session file '%s': %s", session_info_path, exc)
        session_data["background_ingest_supported"] = False

        raw_items: list[dict[str, Any]] = []
        results_path = session_dir / "results.json"
        if results_path.exists():
            try:
                loaded_items = json.loads(await asyncio.to_thread(results_path.read_text, encoding="utf-8"))
                if isinstance(loaded_items, list):
                    raw_items = [item for item in loaded_items if isinstance(item, dict)]
                    if len(raw_items) != len(loaded_items):
                        logger.warning("Ignoring malformed items in crawl results file '%s'.", results_path)
                else:
                    logger.warning("Ignoring malformed crawl results file '%s'.", results_path)
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                logger.warning("Could not read crawl results file '%s': %s", results_path, exc)

        detailed_items = []
        for it in raw_items:
            art_dir_str = it.get("artifact_dir")
            page_hash = Path(art_dir_str).name if art_dir_str else (it.get("page_hash") or "")
            enriched = await asyncio.to_thread(
                self.enrich_item_with_artifacts,
                page_hash,
                self.base_data_dir,
            )
            detailed_items.append({
                "url": it.get("url", ""),
                "title": it.get("title", ""),
                "status": it.get("status", "unknown"),
                "page_hash": page_hash,
                "duration_seconds": it.get("duration_seconds", 0),
                "pdf_count": enriched["pdf_count"],
                "image_count": enriched["image_count"],
                "pdfs": enriched["pdfs"],
                "images": enriched["images"],
                "markdown_content": enriched["markdown_content"],
                "markdown_length": enriched["markdown_length"],
                "is_meaningful_markdown": enriched["is_meaningful_markdown"],
                "has_ocr": enriched["has_ocr"],
                "is_ingested": enriched["is_ingested"],
                "ingested_at": enriched["ingested_at"],
                "errors": it.get("errors", []),
            })

        return safe_session_id, {"session": session_data, "items": detailed_items}

    def resolve_media_file(
        self,
        page_hash: str,
        media_type: str,
        filename: str,
    ) -> tuple[Path, str, str]:
        safe_hash = Path(page_hash).name
        safe_media = Path(media_type).name
        safe_name = Path(filename).name

        if safe_media not in ("pdfs", "images"):
            raise BadRequestException(message="Danh mục media không hợp lệ.")

        base_pages_dir = (self.base_data_dir / "pages").resolve()
        file_path = (base_pages_dir / safe_hash / safe_media / safe_name).resolve()

        if not file_path.is_relative_to(base_pages_dir) or not file_path.exists() or not file_path.is_file():
            raise EntityNotFoundException(message="Tệp media không tồn tại hoặc đã bị xóa.")

        mime_type, _ = mimetypes.guess_type(str(file_path))
        if not mime_type:
            mime_type = "application/pdf" if safe_media == "pdfs" else "application/octet-stream"

        return file_path, mime_type, safe_name
