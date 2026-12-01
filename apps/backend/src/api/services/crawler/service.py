"""Orchestration service for direct crawling, URL discovery, review queue, batch sessions, and media artifacts."""

import asyncio
from datetime import datetime, timezone
import json
import mimetypes
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

from api.constants.enums import CrawlItemStatus, CrawlSessionStatus
from api.core.config import settings
from api.core.exceptions import BadRequestException, ConflictException, EntityNotFoundException
from api.repositories.crawl_session import CrawlSessionRepository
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
from api.services.crawler.ingestion.adapter import CrawlIngestionAdapter
from api.services.crawler.registry.review_queue import ReviewQueueManager
from api.services.crawler.task_manager import crawl_task_manager, run_background_crawl_session


class CrawlerService:
    """Business logic and orchestration layer for all crawler workflows."""

    def __init__(
        self,
        session_repo: CrawlSessionRepository | None = None,
        adapter: CrawlIngestionAdapter | None = None,
        base_data_dir: Path | None = None,
    ):
        self.session_repo = session_repo
        self.adapter = adapter
        self.base_data_dir = base_data_dir or Path(settings.CRAWLER_DATA_DIR)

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
        return {
            "session_id": db_session.session_id_str,
            "status": cls._format_status(db_session.status, CrawlSessionStatus),
            "total_urls": db_session.total_urls,
            "completed_urls": db_session.completed_urls,
            "successful": db_session.successful,
            "failed": db_session.failed,
            "duration_seconds": db_session.duration_seconds,
            "source_domain": db_session.source_domain,
            "started_at": db_session.started_at.isoformat() if db_session.started_at else None,
            "completed_at": db_session.completed_at.isoformat() if db_session.completed_at else None,
            "error_message": db_session.error_message,
        }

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
                    is_ingested = True
                    try:
                        with open(ingest_file, "r", encoding="utf-8") as f:
                            ing_data = json.load(f)
                            ingested_at = ing_data.get("ingested_at")
                    except Exception:
                        pass

                pdfs_dir = art_dir / "pdfs"
                if pdfs_dir.exists() and pdfs_dir.is_dir():
                    for p in sorted(pdfs_dir.glob("*")):
                        if p.is_file():
                            pdf_list.append({
                                "name": p.name,
                                "size": p.stat().st_size,
                                "url": f"/api/v1/crawler/media/{safe_hash}/pdfs/{p.name}",
                            })

                imgs_dir = art_dir / "images"
                if imgs_dir.exists() and imgs_dir.is_dir():
                    for img in sorted(imgs_dir.glob("*")):
                        if img.is_file():
                            img_list.append({
                                "name": img.name,
                                "size": img.stat().st_size,
                                "url": f"/api/v1/crawler/media/{safe_hash}/images/{img.name}",
                            })

                content_file = art_dir / "content.md"
                if content_file.exists():
                    try:
                        markdown_content = content_file.read_text(encoding="utf-8")
                    except Exception:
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
        try:
            result = await engine.crawl_url(payload.url)
        except Exception as e:
            raise BadRequestException(message=f"Crawl failed for '{payload.url}': {str(e)}") from e

        content_len = 0
        if result.markdown_path and result.markdown_path.exists():
            try:
                content_len = result.markdown_path.stat().st_size
            except Exception:
                content_len = 0

        status_val = getattr(result.status, "value", str(result.status))
        error_msg = "; ".join(result.errors) if result.errors else None

        response_data: dict[str, Any] = {
            "url": result.url,
            "status": status_val,
            "title": result.title,
            "content_length": content_len,
            "media_count": result.pdf_count + result.image_count,
            "page_dir": str(result.artifact_dir) if result.artifact_dir else None,
            "error_message": error_msg,
            "ingested": False,
            "published": False,
        }

        if payload.auto_ingest and result.artifact_dir and self.adapter is not None:
            ingest_results = await self.adapter.ingest_page(
                page_dir=result.artifact_dir,
                category_id=payload.category_id,
                auto_publish=payload.auto_publish,
                created_by_id=created_by_id,
            )
            response_data["ingested"] = True
            response_data["published"] = bool(payload.auto_publish)
            response_data["ingest_results"] = [r.model_dump() for r in ingest_results]

        return response_data

    async def discover_urls(self, payload: DiscoverRequest) -> dict[str, Any]:
        discovery_engine = DiscoveryEngine()
        try:
            result = await discovery_engine.discover(payload.url, max_items=payload.max_items)
        except Exception as e:
            raise BadRequestException(message=f"Discovery failed for '{payload.url}': {str(e)}") from e

        queue_manager = ReviewQueueManager()
        saved_file = queue_manager.save_discovered(result)

        return {
            "source_url": result.source_url,
            "source_type": getattr(result.source_type, "value", str(result.source_type)),
            "total_discovered": result.total_discovered,
            "items": [item.model_dump() for item in result.items],
            "queue_file": saved_file.name,
        }

    def get_queue(self) -> dict[str, Any]:
        queue_dir = self.base_data_dir / "crawl-queue"
        queue_dir.mkdir(parents=True, exist_ok=True)

        discovered_files = sorted(
            queue_dir.glob("discovered_*.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        approved_file = queue_dir / "approved.json"

        discovered_summary = []
        for df in discovered_files[:10]:
            try:
                with open(df, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    discovered_summary.append({
                        "filename": df.name,
                        "source_url": data.get("source_url"),
                        "total": data.get("total_discovered", len(data.get("items", []))),
                        "created_at": df.stat().st_mtime,
                    })
            except Exception:
                continue

        approved_urls = []
        if approved_file.exists():
            try:
                with open(approved_file, "r", encoding="utf-8") as f:
                    app_data = json.load(f)
                    approved_urls = app_data.get("urls", [])
            except Exception:
                pass

        return {
            "discovered_files": discovered_summary,
            "approved_total": len(approved_urls),
            "approved_urls": approved_urls,
        }

    def approve_queue_urls(self, payload: ApproveQueueRequest) -> dict[str, Any]:
        queue_manager = ReviewQueueManager()
        queue_dir = queue_manager.queue_dir

        if payload.queue_file:
            safe_filename = Path(payload.queue_file).name
            target_file = queue_dir / safe_filename
        else:
            candidates = sorted(
                queue_dir.glob("discovered_*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if not candidates:
                raise EntityNotFoundException(message="No discovered candidate files found in queue.")
            target_file = candidates[0]

        if not target_file.exists():
            raise EntityNotFoundException(message=f"Queue file '{target_file.name}' not found.")

        out_file = queue_manager.approve_items(
            discovered_file=target_file,
            approved_urls=payload.approved_urls,
            approve_all=payload.approve_all,
        )
        approved = queue_manager.load_approved_urls(out_file)

        return {
            "approved_file": out_file.name,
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

        queue_manager = ReviewQueueManager()
        approved_file = queue_manager.queue_dir / "approved.json"
        if not approved_file.exists():
            raise BadRequestException(message="Hàng đợi duyệt hiện đang trống.")

        urls = queue_manager.load_approved_urls(approved_file)
        if not urls:
            raise BadRequestException(message="Hàng đợi duyệt hiện không có liên kết nào để thu thập.")

        now_utc = datetime.now(timezone.utc)
        session_id = f"batch_{now_utc.strftime('%Y%m%d_%H%M%S')}"
        source_domain = None
        try:
            source_domain = urlparse(urls[0]).netloc
        except Exception:
            pass

        db_session = await self.session_repo.create_session(
            session_id_str=session_id,
            total_urls=len(urls),
            source_domain=source_domain,
            started_at=now_utc,
        )

        bg_task = asyncio.create_task(
            run_background_crawl_session(
                session_id=session_id,
                urls=urls,
                max_concurrency=payload.max_concurrency,
                auto_ingest=payload.auto_ingest,
                auto_publish=payload.auto_publish,
                category_id=payload.category_id,
                clear_queue=payload.clear_queue,
                created_by_id=created_by_id,
                source_domain=source_domain,
                session_uuid=db_session.id,
            )
        )
        crawl_task_manager.register(session_id, bg_task)

        return StartQueueResponse(
            session_id=session_id,
            status="in_progress",
            total_urls=len(urls),
            message="Phiên thu thập đã được khởi chạy ngầm thành công. Bạn có thể theo dõi tiến độ theo thời gian thực.",
        )

    @staticmethod
    def clear_queue() -> dict[str, Any]:
        ReviewQueueManager().clear_approved_queue()
        return {"approved_total": 0, "approved_urls": []}

    @staticmethod
    def remove_queue_item(url: str) -> dict[str, Any]:
        updated = ReviewQueueManager().remove_approved_url(url)
        return {"approved_total": len(updated), "approved_urls": updated}

    async def ingest_artifacts(
        self,
        payload: IngestSessionRequest,
        created_by_id: UUID,
    ) -> tuple[str, dict[str, Any]]:
        if self.adapter is None:
            raise BadRequestException(message="Crawler ingestion adapter is not configured.")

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
            )
            return (
                f"Ingested {len(results)} documents from page.",
                {"results": [r.model_dump() for r in results]},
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
                    with open(s_path, "r", encoding="utf-8") as f:
                        legacy_data = json.load(f)
                        if not legacy_data.get("session_id"):
                            legacy_data["session_id"] = sid
                        results.append(legacy_data)
                        seen_ids.add(sid)
                except Exception:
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
                enriched = self.enrich_item_with_artifacts(item_hash, self.base_data_dir)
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
                with open(session_info_path, "r", encoding="utf-8") as f:
                    session_data = json.load(f)
            except Exception:
                pass

        raw_items: list[dict[str, Any]] = []
        results_path = session_dir / "results.json"
        if results_path.exists():
            try:
                with open(results_path, "r", encoding="utf-8") as f:
                    raw_items = json.load(f)
            except Exception:
                pass

        detailed_items = []
        for it in raw_items:
            art_dir_str = it.get("artifact_dir")
            page_hash = Path(art_dir_str).name if art_dir_str else (it.get("page_hash") or "")
            enriched = self.enrich_item_with_artifacts(page_hash, self.base_data_dir)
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
