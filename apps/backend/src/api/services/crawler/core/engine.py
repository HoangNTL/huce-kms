import asyncio
import hashlib
import logging
import re
import shutil
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

import httpx

from api.core.config import settings
from api.services.crawler.core.extractor import HtmlExtractor
from api.services.crawler.core.fetcher import HttpFetcher
from api.services.crawler.core.file_downloader import FileDownloader
from api.services.crawler.core.html_cleaner import HtmlCleaner
from api.services.crawler.core.link_discoverer import LinkDiscoverer
from api.services.crawler.core.markdown_converter import MarkdownConverter
from api.services.crawler.deduplicator import Deduplicator
from api.services.crawler.exceptions import CrawlerException
from api.services.crawler.schemas import (
    BatchCrawlResult,
    CrawledMediaItem,
    CrawlResult,
    PageContentMeta,
    PageCrawlStatus,
    PageMediaMeta,
    PageMetadata,
    PageSourceMeta,
)
from api.services.crawler.storage.artifact_storage import ArtifactStorage

logger = logging.getLogger("huce_kms.crawler.engine")


class CrawlerCoreEngine:
    """Orchestrates single-URL fetch, media extraction, boilerplate cleaning, conversion and artifact storage."""

    def __init__(
        self,
        base_data_dir: Path | None = None,
        allowed_domains: list[str] | None = None,
        check_dns: bool = True,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.fetcher = HttpFetcher(
            allowed_domains=allowed_domains,
            check_dns=check_dns,
            transport=transport,
        )
        self.storage = ArtifactStorage(base_dir=base_data_dir)
        self.check_dns = check_dns

    async def _download_media_batch(
        self,
        client: httpx.AsyncClient,
        links: list,
        dest_dir: Path,
        media_type: str,
        media_mapping: dict[str, str],
        errors: list[str],
        include_preferred_name: bool = False,
    ) -> list[CrawledMediaItem]:
        """Download a batch of PDF or image links and track successes/failures."""
        folder = "pdfs" if media_type == "pdf" else "images"
        items: list[CrawledMediaItem] = []

        for link in links:
            try:
                kwargs: dict = {
                    "client": client,
                    "url": link.url,
                    "dest_dir": dest_dir,
                    "media_type": media_type,
                    "max_size_mb": settings.CRAWLER_MAX_FILE_SIZE_MB,
                    "url_validator": self.fetcher.validate_crawl_url,
                    "max_retries": settings.CRAWLER_MAX_RETRIES,
                    "retry_waiter": self.fetcher.wait_before_retry,
                }
                if include_preferred_name:
                    kwargs["preferred_name"] = link.title

                res = await FileDownloader.download_file_stream(**kwargs)
                items.append(
                    CrawledMediaItem(
                        url=link.url,
                        local_path=f"{folder}/{res.file_name}",
                        file_name=res.file_name,
                        file_size=res.file_size,
                        file_hash=res.file_hash,
                        mime_type=res.mime_type,
                        media_type=media_type,
                        status="success",
                    )
                )
                media_mapping[link.url] = f"./{folder}/{res.file_name}"
            except (CrawlerException, OSError, httpx.HTTPError, ValueError) as e:
                err_msg = f"Failed to download {media_type} '{link.url}': {e}"
                logger.warning(err_msg)
                errors.append(err_msg)
                items.append(
                    CrawledMediaItem(
                        url=link.url,
                        local_path="",
                        file_name="",
                        file_size=0,
                        file_hash="",
                        mime_type="",
                        media_type=media_type,
                        status="failed",
                        error=str(e),
                    )
                )

        return items

    async def crawl_url(
        self,
        url: str,
        skip_media: bool = False,
        session_id: str | None = None,
        conditional_headers: dict[str, str] | None = None,
    ) -> CrawlResult:
        """Execute full crawl pipeline for a single target URL."""
        start_time = time.perf_counter()
        errors: list[str] = []

        # 1. Fetch URL (HTML or direct binary document such as PDF/DOCX/XLSX)
        validators = conditional_headers or {}
        fetch_res = await self.fetcher.fetch_html(
            url,
            etag=validators.get("etag"),
            last_modified=validators.get("last_modified"),
            validator_url=validators.get("validator_url"),
        )
        if fetch_res.not_modified:
            page_dir = self.storage.get_page_dir(url)
            content_path = page_dir / "content.md"
            metadata_path = page_dir / "metadata.json"
            try:
                existing_metadata = PageMetadata.model_validate_json(
                    await asyncio.to_thread(metadata_path.read_text, encoding="utf-8")
                )
                if not content_path.is_file():
                    raise OSError("Cached crawl content is missing.")
                for media_item in existing_metadata.media.pdfs + existing_metadata.media.images:
                    if media_item.status != "success":
                        continue
                    relative_path = Path(media_item.local_path)
                    if relative_path.is_absolute() or ".." in relative_path.parts:
                        raise OSError("Cached crawl media path is invalid.")
                    if not (page_dir / relative_path).is_file():
                        raise OSError(f"Cached crawl media is missing: {relative_path}.")
            except (OSError, ValueError):
                logger.warning("Received 304 for '%s' but local artifacts are unavailable; fetching without validators.", url)
                fetch_res = await self.fetcher.fetch_html(url)
                if fetch_res.not_modified:
                    raise CrawlerException(
                        f"Server returned 304 for '{url}' without usable local crawl artifacts.",
                        url=url,
                    )
            else:
                duration = round(time.perf_counter() - start_time, 2)
                return CrawlResult(
                    url=url,
                    status="success",
                    title=existing_metadata.content.title,
                    page_hash=page_dir.name,
                    artifact_dir=page_dir,
                    markdown_path=content_path,
                    metadata_path=metadata_path,
                    pdf_count=sum(item.status == "success" for item in existing_metadata.media.pdfs),
                    image_count=sum(item.status == "success" for item in existing_metadata.media.images),
                    duration_seconds=duration,
                    final_url=fetch_res.final_url,
                    content_hash=existing_metadata.content.content_hash,
                    etag=fetch_res.etag,
                    last_modified=fetch_res.last_modified,
                    http_status=fetch_res.status_code,
                    not_modified=True,
                )

        final_url = fetch_res.final_url
        domain = urlsplit(final_url).netloc.lower()
        content_type = getattr(fetch_res, "content_type", "text/html") or "text/html"
        raw_bytes = getattr(fetch_res, "raw_bytes", b"") or b""

        if raw_bytes:
            return await self._save_direct_binary_crawl(
                url=url,
                final_url=final_url,
                domain=domain,
                status_code=fetch_res.status_code,
                content_type=content_type,
                raw_bytes=raw_bytes,
                start_time=start_time,
                etag=fetch_res.etag,
                last_modified=fetch_res.last_modified,
            )

        raw_html = fetch_res.html

        # 2. Extract metadata (title, publish date)
        extracted_meta = HtmlExtractor.extract_metadata(raw_html, final_url)
        title = extracted_meta.title

        # 3. Clean boilerplate and isolate main content
        cleaned_res = HtmlCleaner.clean_and_isolate_content(raw_html, final_url)

        # 4. Discover media links (PDFs and genuine content images)
        discovered_media = LinkDiscoverer.discover(cleaned_res.soup, final_url)

        # 5. Prepare page directory and clear stale media artifacts
        page_dir = self.storage.prepare_page_dir(url)
        pdfs_dir = page_dir / "pdfs"
        images_dir = page_dir / "images"
        for media_dir in (pdfs_dir, images_dir):
            if media_dir.exists():
                await asyncio.to_thread(shutil.rmtree, media_dir)
            media_dir.mkdir(parents=True, exist_ok=True)

        # 6. Download media attachments
        crawled_pdfs: list[CrawledMediaItem] = []
        crawled_images: list[CrawledMediaItem] = []
        media_mapping: dict[str, str] = {}

        if not skip_media:
            headers = {"User-Agent": self.fetcher.user_agent}
            client_kwargs = {
                "timeout": httpx.Timeout(self.fetcher.timeout),
                "headers": headers,
            }
            if self.fetcher.transport is not None:
                client_kwargs["transport"] = self.fetcher.transport

            async with httpx.AsyncClient(**client_kwargs) as client:
                crawled_pdfs = await self._download_media_batch(
                    client=client,
                    links=discovered_media.pdfs,
                    dest_dir=pdfs_dir,
                    media_type="pdf",
                    media_mapping=media_mapping,
                    errors=errors,
                    include_preferred_name=True,
                )
                crawled_images = await self._download_media_batch(
                    client=client,
                    links=discovered_media.images,
                    dest_dir=images_dir,
                    media_type="image",
                    media_mapping=media_mapping,
                    errors=errors,
                    include_preferred_name=False,
                )

        # 7. Convert HTML to clean Markdown with local media rewrites
        crawled_at = datetime.now(UTC).isoformat()
        markdown_content = MarkdownConverter.convert(
            html=str(cleaned_res.soup),
            title=title,
            source_url=final_url,
            crawled_at=crawled_at,
            published_at=extracted_meta.published_at,
            media_mapping=media_mapping,
        )

        # Append explicit attachments section for downloaded PDFs
        successful_pdf_items = [p for p in crawled_pdfs if p.status == "success"]
        if successful_pdf_items:
            pdf_section = ["\n\n## Tài liệu đính kèm\n"]
            for p in successful_pdf_items:
                pdf_section.append(f"- [{p.file_name}](./{p.local_path})")
            markdown_content += "\n".join(pdf_section)

        # Note: OCR enrichment for scanned images is deferred to the Ingestion phase
        # to ensure fast crawling speeds, avoid API timeout, and prevent quota waste on discarded drafts.
        hashable_markdown = re.sub(
            r"^- \*\*Ngày crawl:\*\*[^\n]*\n?",
            "",
            markdown_content,
            count=1,
            flags=re.MULTILINE,
        )
        content_hash = Deduplicator.compute_content_hash(hashable_markdown)

        # 8. Create PageMetadata manifest
        crawl_status = "partial" if errors else "success"

        metadata = PageMetadata(
            source=PageSourceMeta(
                url=url,
                canonical_url=final_url,
                domain=domain,
            ),
            content=PageContentMeta(
                title=title,
                published_at=extracted_meta.published_at,
                crawled_at=crawled_at,
                markdown_file="content.md",
                content_hash=content_hash,
            ),
            media=PageMediaMeta(
                pdfs=crawled_pdfs,
                images=crawled_images,
            ),
            crawl=PageCrawlStatus(
                status=crawl_status,
                http_status=fetch_res.status_code,
                error_message="; ".join(errors) if errors else None,
            ),
        )

        # 9. Save artifacts to disk
        self.storage.save_page(
            url=url,
            metadata=metadata,
            raw_html=raw_html,
            markdown_content=markdown_content,
        )

        duration = round(time.perf_counter() - start_time, 2)
        successful_pdfs = sum(1 for p in crawled_pdfs if p.status == "success")
        successful_images = sum(1 for img in crawled_images if img.status == "success")

        return CrawlResult(
            url=url,
            status=crawl_status,
            title=title,
            page_hash=page_dir.name,
            artifact_dir=page_dir,
            markdown_path=page_dir / "content.md",
            metadata_path=page_dir / "metadata.json",
            pdf_count=successful_pdfs,
            image_count=successful_images,
            duration_seconds=duration,
            final_url=final_url,
            content_hash=content_hash,
            etag=fetch_res.etag,
            last_modified=fetch_res.last_modified,
            http_status=fetch_res.status_code,
            errors=errors,
        )

    async def _save_direct_binary_crawl(
        self,
        url: str,
        final_url: str,
        domain: str,
        status_code: int,
        content_type: str,
        raw_bytes: bytes,
        start_time: float,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> CrawlResult:
        """Persist a crawled URL that returned a direct PDF/DOCX/XLSX or image file instead of HTML."""
        ext_map = {
            "application/pdf": ".pdf",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
            "image/png": ".png",
            "image/jpeg": ".jpg",
            "image/webp": ".webp",
            "image/gif": ".gif",
        }
        url_name = unquote(Path(urlsplit(final_url).path).name or Path(urlsplit(url).path).name or "")
        url_ext = Path(url_name).suffix.lower()
        is_image = content_type.startswith("image/") or url_ext in (".png", ".jpg", ".jpeg", ".webp", ".gif")
        default_ext = ext_map.get(content_type, url_ext or (".png" if is_image else ".pdf"))
        media_type = "image" if is_image else "pdf"
        folder = "images" if is_image else "pdfs"

        safe_name = FileDownloader.sanitize_filename(
            url_name or f"{'image' if is_image else 'document'}{default_ext}",
            default_stem="image" if is_image else "document",
            default_ext=default_ext,
        )
        if not FileDownloader.validate_signature(raw_bytes[:32], media_type, file_name=safe_name):
            raise ValueError(f"Unsupported or invalid binary payload from '{final_url}' ({content_type}).")

        page_dir = self.storage.prepare_page_dir(url)
        for media_dir in (page_dir / "pdfs", page_dir / "images"):
            if media_dir.exists():
                await asyncio.to_thread(shutil.rmtree, media_dir)
            media_dir.mkdir(parents=True, exist_ok=True)
        target_dir = page_dir / folder
        dest_file = target_dir / safe_name
        dest_file.write_bytes(raw_bytes)

        file_hash = f"sha256:{hashlib.sha256(raw_bytes).hexdigest()}"
        crawled_at = datetime.now(UTC).isoformat()
        title = Path(safe_name).stem.replace("_", " ").strip() or safe_name

        media_item = CrawledMediaItem(
            url=final_url,
            local_path=f"{folder}/{safe_name}",
            file_name=safe_name,
            file_size=len(raw_bytes),
            file_hash=file_hash,
            mime_type=content_type,
            media_type=media_type,
            status="success",
        )
        body_section = (
            f"![{title}](./{folder}/{safe_name})\n"
            if is_image
            else f"## Tài liệu đính kèm\n\n- [{safe_name}](./{folder}/{safe_name})\n"
        )
        markdown_content = (
            f"# {title}\n\n"
            f"- **Nguồn:** {final_url}\n"
            f"- **Ngày crawl:** {crawled_at}\n\n"
            f"---\n\n"
            f"{body_section}"
        )
        content_hash = file_hash
        metadata = PageMetadata(
            source=PageSourceMeta(url=url, canonical_url=final_url, domain=domain, type="file"),
            content=PageContentMeta(
                title=title,
                published_at=None,
                crawled_at=crawled_at,
                markdown_file="content.md",
                content_hash=content_hash,
            ),
            media=PageMediaMeta(
                pdfs=[] if is_image else [media_item],
                images=[media_item] if is_image else [],
            ),
            crawl=PageCrawlStatus(status="success", http_status=status_code),
        )
        self.storage.save_page(
            url=url,
            metadata=metadata,
            raw_html="",
            markdown_content=markdown_content,
        )
        return CrawlResult(
            url=url,
            status="success",
            title=title,
            page_hash=page_dir.name,
            artifact_dir=page_dir,
            markdown_path=page_dir / "content.md",
            metadata_path=page_dir / "metadata.json",
            pdf_count=0 if is_image else 1,
            image_count=1 if is_image else 0,
            duration_seconds=round(time.perf_counter() - start_time, 2),
            final_url=final_url,
            content_hash=content_hash,
            etag=etag,
            last_modified=last_modified,
            http_status=status_code,
            errors=[],
        )

    async def crawl_batch(
        self,
        urls: list[str],
        max_concurrency: int = 2,
        skip_media: bool = False,
        session_id: str | None = None,
        on_item_completed: Callable[[CrawlResult, int, int], Awaitable[None]] | None = None,
        conditional_headers_by_url: dict[str, dict[str, str]] | None = None,
    ) -> BatchCrawlResult:
        """Crawl a batch of URLs with bounded concurrency, real-time progress callbacks, and session record keeping."""
        if len(urls) > settings.CRAWLER_MAX_URLS_PER_SESSION:
            raise ValueError(
                f"Crawl session has {len(urls)} URLs; the maximum is "
                f"{settings.CRAWLER_MAX_URLS_PER_SESSION}."
            )
        started_at = datetime.now(UTC).isoformat()
        start_time = time.perf_counter()
        active_session_id = session_id or datetime.now(UTC).strftime("%Y-%m-%d_%H%M%S")

        # Initial in-progress session record
        initial_session_info = {
            "session_id": active_session_id,
            "status": "in_progress",
            "started_at": started_at,
            "completed_at": None,
            "duration_seconds": 0.0,
            "total_urls": len(urls),
            "completed_urls": 0,
            "successful": 0,
            "failed": 0,
        }
        self.storage.save_session(active_session_id, initial_session_info, [])

        semaphore = asyncio.Semaphore(max_concurrency)
        results: list[CrawlResult] = []
        progress_lock = asyncio.Lock()
        completed_count = 0
        successful_count = 0
        failed_count = 0

        async def _crawl_single(target_url: str) -> CrawlResult:
            nonlocal completed_count, successful_count, failed_count
            async with semaphore:
                try:
                    res = await self.crawl_url(
                        url=target_url,
                        skip_media=skip_media,
                        session_id=active_session_id,
                        conditional_headers=(conditional_headers_by_url or {}).get(target_url),
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.exception("Failed crawling %s in batch", target_url)
                    page_dir = self.storage.get_page_dir(target_url)
                    res = CrawlResult(
                        url=target_url,
                        status="failed",
                        title=target_url,
                        artifact_dir=page_dir,
                        duration_seconds=0.0,
                        errors=[str(exc)],
                    )

                async with progress_lock:
                    results.append(res)
                    completed_count += 1
                    if res.status in ("success", "partial"):
                        successful_count += 1
                    else:
                        failed_count += 1

                    # Realtime progress update on disk (lightweight session.json only)
                    prog_info = {
                        "session_id": active_session_id,
                        "status": "in_progress",
                        "started_at": started_at,
                        "completed_at": None,
                        "duration_seconds": round(time.perf_counter() - start_time, 2),
                        "total_urls": len(urls),
                        "completed_urls": completed_count,
                        "successful": successful_count,
                        "failed": failed_count,
                    }
                    self.storage.save_session(active_session_id, prog_info, results=None)

                if on_item_completed:
                    try:
                        await on_item_completed(res, completed_count, len(urls))
                    except Exception as cb_err:  # noqa: BLE001 - callback failures must not fail a completed crawl.
                        logger.warning("Error in on_item_completed callback: %s", cb_err)

                return res

        tasks = [asyncio.create_task(_crawl_single(u)) for u in urls]
        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            logger.warning("Batch crawl session '%s' received cancellation signal.", active_session_id)
            for t in tasks:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

            # Save cancelled snapshot on disk
            cancelled_info = {
                "session_id": active_session_id,
                "status": "cancelled",
                "started_at": started_at,
                "completed_at": datetime.now(UTC).isoformat(),
                "duration_seconds": round(time.perf_counter() - start_time, 2),
                "total_urls": len(urls),
                "completed_urls": completed_count,
                "successful": successful_count,
                "failed": failed_count,
            }
            self.storage.save_session(
                active_session_id,
                cancelled_info,
                [r.model_dump(mode="json") for r in results],
            )
            raise

        completed_at = datetime.now(UTC).isoformat()
        duration_seconds = round(time.perf_counter() - start_time, 2)

        session_info = {
            "session_id": active_session_id,
            "status": "completed",
            "started_at": started_at,
            "completed_at": completed_at,
            "duration_seconds": duration_seconds,
            "total_urls": len(urls),
            "completed_urls": completed_count,
            "successful": successful_count,
            "failed": failed_count,
        }
        item_results = [r.model_dump(mode="json") for r in results]
        self.storage.save_session(active_session_id, session_info, item_results)

        return BatchCrawlResult(
            session_id=active_session_id,
            total_urls=len(urls),
            successful=successful_count,
            failed=failed_count,
            started_at=started_at,
            completed_at=completed_at,
            duration_seconds=duration_seconds,
            results=results,
        )
