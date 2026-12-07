import asyncio
import hashlib
import inspect
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, ClassVar
from urllib.parse import unquote, urlsplit

import httpx

from api.services.crawler.exceptions import MediaDownloadException

logger = logging.getLogger("huce_kms.crawler.downloader")


async def _write_chunk_async(file_obj: BinaryIO, chunk: bytes) -> None:
    write_task = asyncio.create_task(asyncio.to_thread(file_obj.write, chunk))
    try:
        await asyncio.shield(write_task)
    except asyncio.CancelledError:
        await write_task
        raise


@dataclass
class DownloadedFileResult:
    """Outcome of downloading a media attachment."""

    file_name: str
    file_path: Path
    file_size: int
    file_hash: str
    mime_type: str
    status: str = "success"
    error: str | None = None


class FileDownloader:
    """Handles async streaming download, file sanitization, signature validation, and hashing."""

    MAX_INTERSTITIAL_BYTES = 512 * 1024  # 512 KB cap for Google Drive HTML interstitials

    SIGNATURES: ClassVar[dict[str, list[bytes]]] = {
        "pdf": [b"%PDF"],
        "docx": [b"PK\x03\x04"],
        "xlsx": [b"PK\x03\x04"],
        "image": [
            b"\x89PNG\r\n\x1a\n",  # PNG
            b"\xff\xd8\xff",  # JPEG
            b"GIF87a",  # GIF
            b"GIF89a",
            b"RIFF",  # WEBP
        ],
    }

    @classmethod
    def validate_signature(cls, header_bytes: bytes, media_type: str, file_name: str = "") -> bool:
        """Verify initial bytes against expected magic file signatures."""
        lower_name = file_name.lower()
        if lower_name.endswith(".docx"):
            effective_type = "docx"
        elif lower_name.endswith(".xlsx"):
            effective_type = "xlsx"
        else:
            effective_type = media_type.lower()
        expected = cls.SIGNATURES.get(effective_type, [])
        if not expected:
            return True
        return any(header_bytes.startswith(sig) for sig in expected)

    @classmethod
    def sanitize_filename(cls, name: str, default_stem: str = "attachment", default_ext: str = "") -> str:
        """Sanitize raw filename, stripping path traversal and invalid characters."""
        clean = unquote(name)
        # Strip directory path
        clean = Path(clean).name

        # Extract extension
        ext_match = re.search(r"(\.[a-zA-Z0-9]+)$", clean)
        ext = ext_match.group(1).lower() if ext_match else default_ext.lower()

        # Clean stem
        stem = re.sub(r"(\.[a-zA-Z0-9]+)$", "", clean)
        stem = re.sub(r"[^\w\s-]", "_", stem)
        stem = re.sub(r"[\s_]+", "_", stem).strip("._")

        if not stem:
            stem = default_stem

        if not ext and default_ext:
            ext = default_ext.lower()

        return f"{stem}{ext}"

    @classmethod
    async def download_file_stream(
        cls,
        client: httpx.AsyncClient,
        url: str,
        dest_dir: Path,
        media_type: str,
        max_size_mb: int = 20,
        preferred_name: str | None = None,
        url_validator: Callable[[str], bool | Awaitable[bool]] | None = None,
        max_redirects: int = 5,
        max_retries: int = 0,
        retry_waiter: Callable[[int, str | None], Awaitable[None]] | None = None,
    ) -> DownloadedFileResult:
        """Stream download a file, enforcing size limits and calculating SHA-256 on the fly with safe redirect checks."""
        dest_dir.mkdir(parents=True, exist_ok=True)
        max_bytes = max_size_mb * 1024 * 1024

        raw_filename = preferred_name or Path(urlsplit(url).path).name or f"file_{media_type}"
        url_ext = Path(urlsplit(url).path).suffix.lower()
        if url_ext in (".pdf", ".docx", ".xlsx") and media_type == "pdf":
            default_ext = url_ext
        else:
            default_ext = ".pdf" if media_type == "pdf" else ".png"
        safe_filename = cls.sanitize_filename(raw_filename, default_stem=f"file_{media_type}", default_ext=default_ext)

        target_path = dest_dir / safe_filename
        # Avoid clashing with existing file in same dir by appending incremental suffix
        counter = 1
        stem = target_path.stem
        suffix = target_path.suffix
        while target_path.exists():
            target_path = dest_dir / f"{stem}_{counter}{suffix}"
            counter += 1

        hasher = hashlib.sha256()
        total_bytes = 0
        mime_type = "application/octet-stream"

        try:
            current_url = url
            stream_ctx = None
            response = None
            try:
                for attempt in range(max_retries + 1):
                    current_url = url
                    retry_request = False
                    try:
                        for _ in range(max_redirects + 1):
                            if url_validator:
                                validation_result = url_validator(current_url)
                                if inspect.isawaitable(validation_result):
                                    await validation_result

                            pending_ctx = client.stream("GET", current_url, follow_redirects=False)
                            response = await pending_ctx.__aenter__()
                            stream_ctx = pending_ctx

                            if response.is_redirect:
                                location = response.headers.get("Location")
                                ctx_to_close = stream_ctx
                                stream_ctx = None
                                await ctx_to_close.__aexit__(None, None, None)
                                if not location:
                                    raise MediaDownloadException(
                                        f"Redirect {response.status_code} missing Location header.",
                                        url=current_url,
                                    )
                                current_url = str(response.url.join(location))
                                continue

                            if response.status_code == 429 or response.status_code >= 500:
                                retry_after = response.headers.get("Retry-After")
                                ctx_to_close = stream_ctx
                                stream_ctx = None
                                await ctx_to_close.__aexit__(None, None, None)
                                if attempt >= max_retries:
                                    raise MediaDownloadException(
                                        f"HTTP {response.status_code} while downloading file.",
                                        url=current_url,
                                    )
                                if retry_waiter is not None:
                                    await retry_waiter(attempt, retry_after)
                                retry_request = True
                                break

                            break
                        else:
                            if stream_ctx is not None:
                                ctx_to_close = stream_ctx
                                stream_ctx = None
                                await ctx_to_close.__aexit__(None, None, None)
                            raise MediaDownloadException(
                                f"Too many redirects (exceeded limit of {max_redirects}) for '{url}'.",
                                url=url,
                            )
                    except httpx.HTTPError:
                        if stream_ctx is not None:
                            ctx_to_close = stream_ctx
                            stream_ctx = None
                            await ctx_to_close.__aexit__(None, None, None)
                        if attempt >= max_retries:
                            raise
                        if retry_waiter is not None:
                            await retry_waiter(attempt, None)
                        retry_request = True

                    if retry_request:
                        continue
                    break

                if response is None or stream_ctx is None:
                    raise MediaDownloadException("No response was received from the file server.", url=url)

                if response.status_code >= 400:
                    raise MediaDownloadException(
                        f"HTTP {response.status_code} while downloading file.",
                        url=current_url,
                    )

                mime_type = response.headers.get("Content-Type", mime_type).split(";")[0].strip()

                content_length_hdr = response.headers.get("Content-Length")
                if content_length_hdr and content_length_hdr.strip().isdigit():
                    declared_size = int(content_length_hdr.strip())
                    if declared_size > max_bytes:
                        raise MediaDownloadException(
                            f"File size ({declared_size} bytes) exceeds maximum allowed limit ({max_size_mb}MB).",
                            url=current_url,
                        )

                # Extract more descriptive filename from Content-Disposition if present
                cd_header = response.headers.get("Content-Disposition", "")
                if cd_header:
                    fn_match = re.search(r"filename\*=UTF-8''([^;]+)", cd_header, re.IGNORECASE)
                    if fn_match:
                        extracted_fn = unquote(fn_match.group(1).strip("\"' "))
                    else:
                        fn_match2 = re.search(r'filename="?([^";]+)"?', cd_header, re.IGNORECASE)
                        extracted_fn = unquote(fn_match2.group(1).strip("\"' ")) if fn_match2 else None

                    if extracted_fn:
                        better_name = cls.sanitize_filename(
                            extracted_fn, default_stem=f"file_{media_type}", default_ext=default_ext
                        )
                        new_target = dest_dir / better_name
                        if new_target != target_path:
                            base_stem = new_target.stem
                            base_suffix = new_target.suffix
                            c = 1
                            while new_target.exists():
                                new_target = dest_dir / f"{base_stem}_{c}{base_suffix}"
                                c += 1
                            target_path = new_target

                stream_iterator = response.aiter_bytes(chunk_size=65536)
                header_buf = bytearray()
                async for chunk in stream_iterator:
                    if not chunk:
                        continue
                    header_buf.extend(chunk)
                    if len(header_buf) >= 32:
                        break
                first_chunk = bytes(header_buf)

                if not first_chunk:
                    raise MediaDownloadException("Received empty file stream.", url=current_url)

                # Handle Google Drive HTML virus scan warning / confirmation interstitial
                if (
                    media_type == "pdf"
                    and first_chunk.startswith((b"<!DOCTYPE", b"<html"))
                    and ("drive.google.com" in current_url or "googleusercontent.com" in current_url)
                ):
                    # Collect bounded interstitial bytes to extract confirm token without exhausting RAM
                    interstitial_cap = min(cls.MAX_INTERSTITIAL_BYTES, max_bytes)
                    interstitial_chunks = [first_chunk[:interstitial_cap]]
                    interstitial_len = len(interstitial_chunks[0])
                    async for extra_chunk in stream_iterator:
                        if not extra_chunk:
                            continue
                        remaining = interstitial_cap - interstitial_len
                        if remaining <= 0:
                            break
                        interstitial_chunks.append(extra_chunk[:remaining])
                        interstitial_len += min(len(extra_chunk), remaining)
                        if interstitial_len >= interstitial_cap:
                            break
                    interstitial_bytes = b"".join(interstitial_chunks)
                    html_text = interstitial_bytes.decode("utf-8", errors="ignore")
                    confirm_match = re.search(r'confirm=([a-zA-Z0-9_-]+)', html_text) or re.search(
                        r'name="confirm"\s+value="([a-zA-Z0-9_-]+)"', html_text
                    )
                    if confirm_match and "confirm=" not in current_url:
                        confirm_token = confirm_match.group(1)
                        sep = "&" if "?" in current_url else "?"
                        confirm_url = f"{current_url}{sep}confirm={confirm_token}"
                        logger.info("Found Google Drive download confirm token. Retrying with confirm token...")
                        ctx_to_close = stream_ctx
                        stream_ctx = None
                        await ctx_to_close.__aexit__(None, None, None)
                        return await cls.download_file_stream(
                            client=client,
                            url=confirm_url,
                            dest_dir=dest_dir,
                            media_type=media_type,
                            max_size_mb=max_size_mb,
                            preferred_name=preferred_name,
                            url_validator=url_validator,
                            max_redirects=max_redirects,
                            max_retries=max_retries,
                            retry_waiter=retry_waiter,
                        )

                if not cls.validate_signature(first_chunk[:32], media_type, file_name=target_path.name):
                    raise MediaDownloadException(
                        f"File signature mismatch for expected type '{media_type}'.",
                        url=current_url,
                    )

                total_bytes = len(first_chunk)
                if total_bytes > max_bytes:
                    raise MediaDownloadException(
                        f"File size exceeds maximum allowed limit ({max_size_mb}MB).",
                        url=current_url,
                    )

                hasher.update(first_chunk)

                file_obj = await asyncio.to_thread(target_path.open, "wb")
                try:
                    await _write_chunk_async(file_obj, first_chunk)
                    async for chunk in stream_iterator:
                        if not chunk:
                            continue

                        total_bytes += len(chunk)
                        if total_bytes > max_bytes:
                            raise MediaDownloadException(
                                f"File size exceeds maximum allowed limit ({max_size_mb}MB).",
                                url=current_url,
                            )

                        hasher.update(chunk)
                        await _write_chunk_async(file_obj, chunk)
                finally:
                    await asyncio.to_thread(file_obj.close)
            finally:
                if stream_ctx is not None:
                    await stream_ctx.__aexit__(None, None, None)

            file_hash = f"sha256:{hasher.hexdigest()}"
            return DownloadedFileResult(
                file_name=target_path.name,
                file_path=target_path,
                file_size=total_bytes,
                file_hash=file_hash,
                mime_type=mime_type,
                status="success",
            )

        except BaseException as e:
            # Clean up partial file on failure or cancellation
            if target_path.exists():
                try:
                    target_path.unlink()
                except OSError as cleanup_error:
                    logger.warning("Failed to remove partial download '%s': %s", target_path, cleanup_error)
            if isinstance(e, Exception):
                logger.warning("Failed to download media '%s': %s", url, e)
            raise
