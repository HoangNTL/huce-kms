import asyncio
import ipaddress
import logging
import socket
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx

from api.core.config import settings
from api.services.crawler.exceptions import FetchException, SSRFBlockedException

logger = logging.getLogger("huce_kms.crawler.fetcher")


@dataclass
class FetchResponse:
    """Result of an HTTP fetch operation (HTML or direct binary document)."""

    status_code: int
    html: str
    final_url: str
    content_type: str = "text/html"
    raw_bytes: bytes = b""
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False


class HttpFetcher:
    """Asynchronous HTTP fetcher with SSRF defense and domain allowlist enforcement."""

    def __init__(
        self,
        allowed_domains: list[str] | None = None,
        timeout: int | None = None,
        max_retries: int | None = None,
        user_agent: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        check_dns: bool = True,
    ):
        self.allowed_domains = allowed_domains or settings.CRAWLER_ALLOWED_DOMAINS
        self.timeout = timeout if timeout is not None else settings.CRAWLER_REQUEST_TIMEOUT
        self.max_retries = max_retries if max_retries is not None else settings.CRAWLER_MAX_RETRIES
        self.user_agent = user_agent or settings.CRAWLER_USER_AGENT
        self.transport = transport
        self.check_dns = check_dns
        self._last_request_by_domain: dict[str, float] = {}
        self._domain_locks: dict[str, asyncio.Lock] = {}
        self._robots_cache: dict[str, RobotFileParser | None] = {}
        self._robots_locks: dict[str, asyncio.Lock] = {}

    def validate_url(self, url: str, check_dns: bool | None = None) -> bool:
        """
        Validate URL against domain allowlist and block private/loopback/reserved IPs.
        Raises SSRFBlockedException if validation fails.
        """
        if check_dns is None:
            check_dns = self.check_dns
        parsed = urlsplit(url)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https"):
            raise SSRFBlockedException(f"Disallowed scheme '{scheme}'. Only HTTP and HTTPS allowed.", url=url)

        hostname = parsed.hostname
        if not hostname:
            raise SSRFBlockedException("URL has no valid hostname.", url=url)

        hostname_lower = hostname.lower()

        # 1. Direct IP check & loopback check
        try:
            direct_ip = ipaddress.ip_address(hostname_lower)
            if direct_ip.is_private or direct_ip.is_loopback or direct_ip.is_reserved or direct_ip.is_link_local:
                raise SSRFBlockedException(f"Direct IP '{direct_ip}' is private or reserved.", url=url)
        except ValueError:
            pass

        if hostname_lower in ("localhost", "localhost.localdomain"):
            raise SSRFBlockedException("Localhost is blocked for security.", url=url)

        # 2. Domain allowlist check
        domain_matched = False
        for allowed in self.allowed_domains:
            allowed_clean = allowed.lower().lstrip(".")
            if hostname_lower == allowed_clean or hostname_lower.endswith(f".{allowed_clean}"):
                domain_matched = True
                break

        if not domain_matched:
            raise SSRFBlockedException(
                f"Domain '{hostname}' is not in allowed domains ({self.allowed_domains}).",
                url=url,
            )

        # 3. DNS Resolution & Private IP check (Anti-SSRF)
        if check_dns:
            try:
                addr_infos = socket.getaddrinfo(hostname_lower, None)
                for addr in addr_infos:
                    ip_str = addr[4][0]
                    ip_obj = ipaddress.ip_address(ip_str)
                    if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_reserved or ip_obj.is_link_local or ip_obj.is_multicast:
                        raise SSRFBlockedException(f"Hostname '{hostname}' resolves to private/reserved IP: {ip_str}", url=url)
            except socket.gaierror as e:
                logger.warning("DNS resolution failed for '%s': %s", hostname, e)
                raise FetchException(f"DNS resolution failed for '{hostname}': {e}", url=url) from e

        return True

    async def validate_url_async(self, url: str) -> bool:
        """Validate a URL and resolve its hostname without blocking the event loop."""
        self.validate_url(url, check_dns=False)
        if not self.check_dns:
            return True

        hostname = urlsplit(url).hostname
        if not hostname:
            raise SSRFBlockedException("URL has no valid hostname.", url=url)
        try:
            addr_infos = await asyncio.get_running_loop().getaddrinfo(
                hostname.lower(),
                None,
                type=socket.SOCK_STREAM,
            )
        except socket.gaierror as exc:
            logger.warning("DNS resolution failed for '%s': %s", hostname, exc)
            raise FetchException(f"DNS resolution failed for '{hostname}': {exc}", url=url) from exc

        for addr in addr_infos:
            ip_str = addr[4][0]
            ip_obj = ipaddress.ip_address(ip_str)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_reserved
                or ip_obj.is_link_local
                or ip_obj.is_multicast
            ):
                raise SSRFBlockedException(
                    f"Hostname '{hostname}' resolves to private/reserved IP: {ip_str}",
                    url=url,
                )
        return True

    async def validate_crawl_url(self, url: str) -> bool:
        """Validate DNS and robots policy before crawling a page or downloading media."""
        await self.validate_url_async(url)
        parsed = urlsplit(url)
        origin = urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))
        if origin in self._robots_cache:
            robots = self._robots_cache[origin]
            if robots is not None and not robots.can_fetch(self.user_agent, url):
                raise FetchException("URL is disallowed by the site's robots.txt policy.", url=url)
        else:
            client_kwargs = {
                "timeout": httpx.Timeout(self.timeout),
                "follow_redirects": False,
                "headers": {"User-Agent": self.user_agent},
            }
            if self.transport is not None:
                client_kwargs["transport"] = self.transport
            async with httpx.AsyncClient(**client_kwargs) as client:
                await self._ensure_robots_allowed(client, url)
        await self._wait_for_domain(url)
        return True

    async def _wait_for_domain(self, url: str) -> None:
        hostname = (urlsplit(url).hostname or "").lower()
        if not hostname:
            return
        lock = self._domain_locks.setdefault(hostname, asyncio.Lock())
        async with lock:
            now = asyncio.get_running_loop().time()
            delay = settings.CRAWLER_DOMAIN_DELAY_SECONDS
            last_request = self._last_request_by_domain.get(hostname)
            if last_request is not None:
                remaining = delay - (now - last_request)
                if remaining > 0:
                    await asyncio.sleep(remaining)
            self._last_request_by_domain[hostname] = asyncio.get_running_loop().time()

    @staticmethod
    def _retry_after_seconds(value: str | None) -> float | None:
        if not value:
            return None
        try:
            return max(0.0, float(value))
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(value)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=UTC)
                return max(0.0, (retry_at - datetime.now(UTC)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                return None

    async def wait_before_retry(self, attempt: int, retry_after: str | None = None) -> None:
        delay = self._retry_after_seconds(retry_after)
        if delay is None:
            delay = settings.CRAWLER_RETRY_BASE_DELAY_SECONDS * (2**attempt)
        await asyncio.sleep(min(delay, settings.CRAWLER_RETRY_MAX_DELAY_SECONDS))

    async def _ensure_robots_allowed(self, client: httpx.AsyncClient, url: str) -> None:
        parsed = urlsplit(url)
        origin = urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))
        lock = self._robots_locks.setdefault(origin, asyncio.Lock())
        async with lock:
            if origin not in self._robots_cache:
                self._robots_cache[origin] = await self._fetch_robots(client, origin, url)
            robots = self._robots_cache[origin]
        if robots is not None and not robots.can_fetch(self.user_agent, url):
            raise FetchException("URL is disallowed by the site's robots.txt policy.", url=url)

    async def _fetch_robots(
        self,
        client: httpx.AsyncClient,
        origin: str,
        requested_url: str,
    ) -> RobotFileParser | None:
        robots_url = f"{origin}/robots.txt"
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            current_url = robots_url
            try:
                for _ in range(6):
                    await self.validate_url_async(current_url)
                    await self._wait_for_domain(current_url)
                    async with client.stream("GET", current_url) as response:
                        if response.is_redirect:
                            location = response.headers.get("Location")
                            if not location:
                                raise FetchException(
                                    "Robots.txt redirect is missing a Location header.",
                                    url=current_url,
                                    status_code=response.status_code,
                                )
                            current_url = str(response.url.join(location))
                            continue

                        if response.status_code == 429 or response.status_code >= 500:
                            last_error = FetchException(
                                f"HTTP {response.status_code} while fetching robots.txt.",
                                url=current_url,
                                status_code=response.status_code,
                            )
                            retry_after = response.headers.get("Retry-After")
                            break
                        if response.status_code >= 400:
                            return None

                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            body.extend(chunk)
                            if len(body) > 512 * 1024:
                                raise FetchException("robots.txt exceeds the 512KB limit.", url=current_url)
                        parser = RobotFileParser()
                        parser.set_url(robots_url)
                        parser.parse(bytes(body).decode("utf-8", errors="replace").splitlines())
                        return parser
                else:
                    raise FetchException("Too many redirects while fetching robots.txt.", url=robots_url)

                if attempt < self.max_retries:
                    await self.wait_before_retry(attempt, retry_after)
                    continue
            except (SSRFBlockedException, FetchException):
                raise
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt < self.max_retries:
                    await self.wait_before_retry(attempt)
                    continue

        raise FetchException(
            f"Unable to retrieve robots.txt before crawling '{requested_url}': {last_error}",
            url=requested_url,
        )

    async def fetch_html(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        validator_url: str | None = None,
    ) -> FetchResponse:
        """Fetch page content asynchronously with redirect safety validation and retries."""
        await self.validate_url_async(url)

        headers = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
        }

        last_error: Exception | None = None
        max_redirects = 5

        for attempt in range(self.max_retries + 1):
            last_error = None
            retry_after: str | None = None
            try:
                client_kwargs = {
                    "timeout": httpx.Timeout(self.timeout),
                    "follow_redirects": False,
                    "headers": headers,
                }
                if self.transport is not None:
                    client_kwargs["transport"] = self.transport

                async with httpx.AsyncClient(**client_kwargs) as client:
                    current_url = url
                    for redirect_count in range(max_redirects + 1):
                        await self.validate_url_async(current_url)
                        await self._ensure_robots_allowed(client, current_url)
                        await self._wait_for_domain(current_url)
                        conditional_headers: dict[str, str] = {}
                        validator_target = validator_url or url
                        if str(httpx.URL(current_url)) == str(httpx.URL(validator_target)):
                            if etag:
                                conditional_headers["If-None-Match"] = etag
                            if last_modified:
                                conditional_headers["If-Modified-Since"] = last_modified
                        async with client.stream(
                            "GET",
                            current_url,
                            headers=conditional_headers or None,
                        ) as response:
                            if response.status_code == httpx.codes.NOT_MODIFIED:
                                return FetchResponse(
                                    status_code=response.status_code,
                                    html="",
                                    final_url=str(response.url),
                                    etag=response.headers.get("ETag") or etag,
                                    last_modified=response.headers.get("Last-Modified") or last_modified,
                                    not_modified=True,
                                )

                            if response.is_redirect:
                                location = response.headers.get("Location")
                                if not location:
                                    raise FetchException(
                                        f"Redirect {response.status_code} missing Location header.",
                                        url=current_url,
                                        status_code=response.status_code,
                                    )
                                current_url = str(response.url.join(location))
                                continue

                            if response.status_code == 429 or response.status_code >= 500:
                                last_error = FetchException(
                                    f"HTTP {response.status_code} error while fetching page.",
                                    url=current_url,
                                    status_code=response.status_code,
                                )
                                retry_after = response.headers.get("Retry-After")
                                break

                            if response.status_code >= 400:
                                raise FetchException(
                                    f"HTTP {response.status_code} error while fetching page.",
                                    url=current_url,
                                    status_code=response.status_code,
                                )

                            raw_ct = response.headers.get("Content-Type", "text/html")
                            content_type = raw_ct.split(";")[0].strip().lower()
                            if content_type in ("application/msword", "application/vnd.ms-excel"):
                                raise FetchException(
                                    f"Unsupported legacy Office format '{content_type}'. Only PDF, DOCX, XLSX, HTML, and images are supported.",
                                    url=current_url,
                                    status_code=response.status_code,
                                )

                            max_bytes = settings.CRAWLER_MAX_FILE_SIZE_MB * 1024 * 1024
                            content_length_hdr = response.headers.get("Content-Length")
                            if content_length_hdr and content_length_hdr.isdigit() and int(content_length_hdr) > max_bytes:
                                raise FetchException(
                                    f"Response size exceeds maximum allowed limit ({settings.CRAWLER_MAX_FILE_SIZE_MB}MB).",
                                    url=current_url,
                                )

                            chunks: list[bytes] = []
                            total_bytes = 0
                            async for chunk in response.aiter_bytes():
                                if not chunk:
                                    continue
                                total_bytes += len(chunk)
                                if total_bytes > max_bytes:
                                    raise FetchException(
                                        f"Response size exceeds maximum allowed limit ({settings.CRAWLER_MAX_FILE_SIZE_MB}MB).",
                                        url=current_url,
                                    )
                                chunks.append(chunk)
                            payload = b"".join(chunks)

                            is_binary_doc = content_type.startswith(
                                (
                                    "application/pdf",
                                    "application/vnd.openxmlformats-officedocument",
                                    "application/octet-stream",
                                    "image/",
                                )
                            )
                            decoded_html = (
                                ""
                                if is_binary_doc
                                else payload.decode(response.charset_encoding or "utf-8", errors="replace")
                            )
                            return FetchResponse(
                                status_code=response.status_code,
                                html=decoded_html,
                                final_url=str(response.url),
                                content_type=content_type,
                                raw_bytes=payload if is_binary_doc else b"",
                                etag=response.headers.get("ETag"),
                                last_modified=response.headers.get("Last-Modified"),
                            )

                    if last_error is not None and isinstance(last_error, FetchException):
                        if attempt < self.max_retries:
                            await self.wait_before_retry(attempt, retry_after)
                            continue
                        break
                    raise FetchException(
                        f"Too many redirects (exceeded limit of {max_redirects}) for '{url}'.",
                        url=url,
                    )

            except (SSRFBlockedException, FetchException):
                raise
            except httpx.HTTPError as e:
                last_error = e
                logger.warning("Fetch attempt %d failed for '%s': %s", attempt + 1, url, e)
                if attempt == self.max_retries:
                    break
                await self.wait_before_retry(attempt)

        raise FetchException(f"Failed to fetch '{url}' after {self.max_retries + 1} attempts: {last_error}", url=url)

    async def aclose(self) -> None:
        """Close any persistent connections or resources."""

