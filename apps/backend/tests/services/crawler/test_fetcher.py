import asyncio
import socket
import unittest
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from api.core.config import settings
from api.services.crawler.core.fetcher import HttpFetcher
from api.services.crawler.exceptions import FetchException, SSRFBlockedException


class TestHttpFetcher(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fetcher = HttpFetcher(allowed_domains=["huce.edu.vn"], check_dns=False)
        delay_patch = patch.object(settings, "CRAWLER_DOMAIN_DELAY_SECONDS", 0)
        delay_patch.start()
        self.addCleanup(delay_patch.stop)

    def test_blocks_disallowed_domain(self):
        with self.assertRaises(SSRFBlockedException):
            self.fetcher.validate_url("https://malicious-site.com/hack")

    def test_blocks_localhost_and_private_ip(self):
        for bad_url in [
            "http://localhost:8000",
            "http://127.0.0.1:8000",
            "http://192.168.1.1",
            "http://10.0.0.1",
            "http://172.16.0.1",
            "http://169.254.169.254",
        ]:
            with self.subTest(url=bad_url), self.assertRaises(SSRFBlockedException):
                self.fetcher.validate_url(bad_url)

    def test_allows_valid_huce_subdomain(self):
        self.assertTrue(self.fetcher.validate_url("https://ctsv.huce.edu.vn/gioi-thieu"))
        self.assertTrue(self.fetcher.validate_url("https://daotao.huce.edu.vn/thong-bao"))
        self.assertTrue(self.fetcher.validate_url("https://huce.edu.vn"))

    async def test_fetch_html_success(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, html="<html><body><h1>Test</h1></body></html>", request=request)

        fetcher = HttpFetcher(
            allowed_domains=["huce.edu.vn"],
            transport=httpx.MockTransport(handler),
            check_dns=False,
        )
        res = await fetcher.fetch_html("https://huce.edu.vn")
        self.assertEqual(res.status_code, 200)
        self.assertIn("<h1>Test</h1>", res.html)
        self.assertEqual(res.final_url, "https://huce.edu.vn")

    async def test_fetch_html_sends_conditional_headers_and_returns_not_modified(self):
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.url.path == "/robots.txt":
                return httpx.Response(200, text="User-agent: *\n", request=request)
            return httpx.Response(
                304,
                headers={"ETag": '"revision-2"'},
                request=request,
            )

        fetcher = HttpFetcher(
            allowed_domains=["huce.edu.vn"],
            transport=httpx.MockTransport(handler),
            check_dns=False,
            max_retries=0,
        )
        response = await fetcher.fetch_html(
            "https://huce.edu.vn/notice",
            etag='"revision-1"',
            last_modified="Wed, 21 Oct 2015 07:28:00 GMT",
        )

        page_request = requests[-1]
        self.assertEqual(page_request.headers["If-None-Match"], '"revision-1"')
        self.assertEqual(
            page_request.headers["If-Modified-Since"],
            "Wed, 21 Oct 2015 07:28:00 GMT",
        )
        self.assertTrue(response.not_modified)
        self.assertEqual(response.status_code, 304)
        self.assertEqual(response.html, "")
        self.assertEqual(response.etag, '"revision-2"')
        self.assertEqual(response.last_modified, "Wed, 21 Oct 2015 07:28:00 GMT")

    async def test_conditional_headers_follow_redirect_to_cached_final_url(self):
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.url.path == "/robots.txt":
                return httpx.Response(200, text="User-agent: *\n", request=request)
            if request.url.path == "/old":
                return httpx.Response(301, headers={"Location": "/current"}, request=request)
            return httpx.Response(304, request=request)

        fetcher = HttpFetcher(
            allowed_domains=["huce.edu.vn"],
            transport=httpx.MockTransport(handler),
            check_dns=False,
            max_retries=0,
        )
        response = await fetcher.fetch_html(
            "https://huce.edu.vn/old",
            etag='"revision-1"',
            validator_url="https://huce.edu.vn/current",
        )

        page_requests = [request for request in requests if request.url.path != "/robots.txt"]
        self.assertNotIn("If-None-Match", page_requests[0].headers)
        self.assertEqual(page_requests[1].headers["If-None-Match"], '"revision-1"')
        self.assertTrue(response.not_modified)

    async def test_fetch_html_returns_validators_from_successful_response(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text="Current content",
                headers={
                    "ETag": '"revision-1"',
                    "Last-Modified": "Wed, 21 Oct 2015 07:28:00 GMT",
                },
                request=request,
            )

        fetcher = HttpFetcher(
            allowed_domains=["huce.edu.vn"],
            transport=httpx.MockTransport(handler),
            check_dns=False,
            max_retries=0,
        )
        response = await fetcher.fetch_html("https://huce.edu.vn/notice")

        self.assertFalse(response.not_modified)
        self.assertEqual(response.etag, '"revision-1"')
        self.assertEqual(response.last_modified, "Wed, 21 Oct 2015 07:28:00 GMT")

    async def test_fetch_html_raises_on_http_error(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404, request=request)

        fetcher = HttpFetcher(
            allowed_domains=["huce.edu.vn"],
            transport=httpx.MockTransport(handler),
            check_dns=False,
        )
        with self.assertRaises(FetchException):
            await fetcher.fetch_html("https://huce.edu.vn/missing")

    async def test_redirect_to_private_ip_blocked_before_execution(self):
        called_urls = []

        def handler(request: httpx.Request) -> httpx.Response:
            called_urls.append(str(request.url))
            if str(request.url) == "https://huce.edu.vn/redirect-trap":
                return httpx.Response(302, headers={"Location": "http://127.0.0.1:8000/secret"}, request=request)
            return httpx.Response(200, text="Secret data", request=request)

        fetcher = HttpFetcher(
            allowed_domains=["huce.edu.vn"],
            transport=httpx.MockTransport(handler),
            check_dns=False,
        )

        with self.assertRaises(SSRFBlockedException):
            await fetcher.fetch_html("https://huce.edu.vn/redirect-trap")

        # Crucial security check: 127.0.0.1 must NEVER have been requested!
        self.assertEqual(
            called_urls,
            ["https://huce.edu.vn/robots.txt", "https://huce.edu.vn/redirect-trap"],
        )

    async def test_redirect_to_disallowed_domain_blocked(self):
        called_urls = []

        def handler(request: httpx.Request) -> httpx.Response:
            called_urls.append(str(request.url))
            if request.url.path == "/robots.txt":
                return httpx.Response(200, text="User-agent: *\n", request=request)
            return httpx.Response(302, headers={"Location": "https://attacker.com/pwn"}, request=request)

        fetcher = HttpFetcher(
            allowed_domains=["huce.edu.vn"],
            transport=httpx.MockTransport(handler),
            check_dns=False,
        )

        with self.assertRaises(SSRFBlockedException):
            await fetcher.fetch_html("https://huce.edu.vn/jump")

        self.assertEqual(called_urls, ["https://huce.edu.vn/robots.txt", "https://huce.edu.vn/jump"])

    async def test_safe_redirect_succeeds(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == "https://huce.edu.vn/old-page":
                return httpx.Response(301, headers={"Location": "https://daotao.huce.edu.vn/new-page"}, request=request)
            if str(request.url) == "https://daotao.huce.edu.vn/new-page":
                return httpx.Response(200, html="<html><body>Final page</body></html>", request=request)
            return httpx.Response(404, request=request)

        fetcher = HttpFetcher(
            allowed_domains=["huce.edu.vn"],
            transport=httpx.MockTransport(handler),
            check_dns=False,
        )

        res = await fetcher.fetch_html("https://huce.edu.vn/old-page")
        self.assertEqual(res.status_code, 200)
        self.assertIn("Final page", res.html)
        self.assertEqual(res.final_url, "https://daotao.huce.edu.vn/new-page")

    async def test_rejects_legacy_doc_and_xls_before_buffering(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"Content-Type": "application/msword"},
                content=b"\xd0\xcf\x11\xe0dummy",
                request=request,
            )

        fetcher = HttpFetcher(
            allowed_domains=["huce.edu.vn"],
            transport=httpx.MockTransport(handler),
            check_dns=False,
        )

        with self.assertRaises(FetchException) as ctx:
            await fetcher.fetch_html("https://huce.edu.vn/legacy.doc")
        self.assertIn("Unsupported legacy Office format", str(ctx.exception))

    async def test_async_dns_resolution_rejects_private_addresses(self):
        fetcher = HttpFetcher(allowed_domains=["huce.edu.vn"], check_dns=True)
        resolver = AsyncMock(
            return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 0))
            ]
        )
        fake_loop = SimpleNamespace(getaddrinfo=resolver)

        with (
            patch("api.services.crawler.core.fetcher.asyncio.get_running_loop", return_value=fake_loop),
            self.assertRaises(SSRFBlockedException),
        ):
            await fetcher.validate_url_async("https://huce.edu.vn/")

        resolver.assert_awaited_once_with("huce.edu.vn", None, type=socket.SOCK_STREAM)

    async def test_retries_server_errors_and_honors_retry_after(self):
        page_requests = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal page_requests
            if request.url.path == "/robots.txt":
                return httpx.Response(200, text="User-agent: *\n", request=request)
            page_requests += 1
            if page_requests == 1:
                return httpx.Response(503, headers={"Retry-After": "2"}, request=request)
            return httpx.Response(200, text="Recovered", request=request)

        fetcher = HttpFetcher(
            allowed_domains=["huce.edu.vn"],
            transport=httpx.MockTransport(handler),
            check_dns=False,
            max_retries=1,
        )
        with patch("api.services.crawler.core.fetcher.asyncio.sleep", new_callable=AsyncMock) as sleep:
            response = await fetcher.fetch_html("https://huce.edu.vn/retry")

        self.assertEqual(response.html, "Recovered")
        self.assertEqual(page_requests, 2)
        sleep.assert_awaited_once_with(2.0)

    async def test_robots_txt_blocks_disallowed_path(self):
        requested_urls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requested_urls.append(str(request.url))
            return httpx.Response(
                200,
                text="User-agent: *\nDisallow: /private\n",
                request=request,
            )

        fetcher = HttpFetcher(
            allowed_domains=["huce.edu.vn"],
            transport=httpx.MockTransport(handler),
            check_dns=False,
            max_retries=0,
        )
        with self.assertRaises(FetchException) as ctx:
            await fetcher.fetch_html("https://huce.edu.vn/private/report")

        self.assertIn("robots.txt", str(ctx.exception))
        self.assertEqual(requested_urls, ["https://huce.edu.vn/robots.txt"])

    async def test_domain_delay_applies_between_requests(self):
        fetcher = HttpFetcher(allowed_domains=["huce.edu.vn"], check_dns=False)
        fetcher._last_request_by_domain["huce.edu.vn"] = asyncio.get_running_loop().time()

        with (
            patch.object(settings, "CRAWLER_DOMAIN_DELAY_SECONDS", 1.0),
            patch("api.services.crawler.core.fetcher.asyncio.sleep", new_callable=AsyncMock) as sleep,
        ):
            await fetcher._wait_for_domain("https://huce.edu.vn/page")

        sleep.assert_awaited_once()

    def test_retry_after_parses_timezone_aware_http_date(self):
        future_dt = datetime.now(UTC) + timedelta(seconds=60)
        http_date = format_datetime(future_dt, usegmt=True)
        seconds = HttpFetcher._retry_after_seconds(http_date)
        self.assertIsNotNone(seconds)
        self.assertGreater(seconds, 30.0)
        self.assertLessEqual(seconds, 65.0)

    def test_validate_url_fails_closed_on_dns_error(self):
        fetcher = HttpFetcher(allowed_domains=["huce.edu.vn"], check_dns=True)
        with (
            patch("api.services.crawler.core.fetcher.socket.getaddrinfo", side_effect=socket.gaierror("DNS down")),
            self.assertRaises(FetchException),
        ):
            fetcher.validate_url("https://huce.edu.vn/")

    async def test_validate_url_async_fails_closed_on_dns_error(self):
        fetcher = HttpFetcher(allowed_domains=["huce.edu.vn"], check_dns=True)
        resolver = AsyncMock(side_effect=socket.gaierror("DNS down"))
        fake_loop = SimpleNamespace(getaddrinfo=resolver)

        with (
            patch("api.services.crawler.core.fetcher.asyncio.get_running_loop", return_value=fake_loop),
            self.assertRaises(FetchException),
        ):
            await fetcher.validate_url_async("https://huce.edu.vn/")

    async def test_validate_crawl_url_skips_client_creation_when_robots_cached(self):
        fetcher = HttpFetcher(allowed_domains=["huce.edu.vn"], check_dns=False)
        fetcher._robots_cache["https://huce.edu.vn"] = None

        with patch("api.services.crawler.core.fetcher.httpx.AsyncClient") as mock_client:
            allowed = await fetcher.validate_crawl_url("https://huce.edu.vn/files/a.pdf")

        self.assertTrue(allowed)
        mock_client.assert_not_called()
