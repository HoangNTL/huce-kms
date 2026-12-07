import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from sqlalchemy.dialects import postgresql

from api.repositories.crawled_url import CrawledUrlRepository


class TestCrawledUrlRepository(unittest.IsolatedAsyncioTestCase):
    async def test_get_conditional_headers_uses_canonical_url_record(self):
        session = AsyncMock()
        result = MagicMock()
        result.one_or_none.return_value = SimpleNamespace(
            etag='"v1"',
            last_modified="Wed, 21 Oct 2015 07:28:00 GMT",
            final_url="https://huce.edu.vn/news",
        )
        session.execute.return_value = result
        repository = CrawledUrlRepository(session)

        headers = await repository.get_conditional_headers(
            "https://huce.edu.vn/news/?utm_source=email"
        )

        self.assertEqual(
            headers,
            {
                "etag": '"v1"',
                "last_modified": "Wed, 21 Oct 2015 07:28:00 GMT",
                "validator_url": "https://huce.edu.vn/news",
            },
        )
        statement = session.execute.await_args.args[0]
        self.assertIn("crawled_urls.url_hash", str(statement))

    async def test_get_conditional_headers_for_urls_batches_records(self):
        session = AsyncMock()
        result = MagicMock()
        normalized_url = "https://huce.edu.vn/news"
        url_hash = hashlib.sha256(normalized_url.encode("utf-8")).hexdigest()
        result.all.return_value = [(url_hash, '"v1"', None, normalized_url)]
        session.execute.return_value = result
        repository = CrawledUrlRepository(session)

        headers = await repository.get_conditional_headers_for_urls(
            ["https://huce.edu.vn/news/?utm_campaign=mailer"]
        )

        self.assertEqual(
            headers,
            {
                "https://huce.edu.vn/news/?utm_campaign=mailer": {
                    "etag": '"v1"',
                    "validator_url": normalized_url,
                }
            },
        )
        session.execute.assert_awaited_once()

    async def test_get_conditional_headers_for_urls_maps_all_urls_sharing_canonical_hash(self):
        session = AsyncMock()
        result = MagicMock()
        normalized_url = "https://huce.edu.vn/news"
        url_hash = hashlib.sha256(normalized_url.encode("utf-8")).hexdigest()
        result.all.return_value = [(url_hash, '"v1"', None, normalized_url)]
        session.execute.return_value = result
        repository = CrawledUrlRepository(session)

        url_a = "https://huce.edu.vn/news/?utm_source=email"
        url_b = "https://huce.edu.vn/news?utm_campaign=mailer"
        headers = await repository.get_conditional_headers_for_urls([url_a, url_b])

        expected = {"etag": '"v1"', "validator_url": normalized_url}
        self.assertEqual(headers[url_a], expected)
        self.assertEqual(headers[url_b], expected)
        self.assertIsNot(headers[url_a], headers[url_b])
        session.execute.assert_awaited_once()

    async def test_record_success_upserts_validator_and_content_metadata(self):
        session = AsyncMock()
        session.execute.return_value = MagicMock()
        repository = CrawledUrlRepository(session)

        await repository.record_success(
            url="https://huce.edu.vn/news/?utm_source=email",
            final_url="https://huce.edu.vn/news/",
            etag='"v2"',
            last_modified="Wed, 21 Oct 2015 07:28:00 GMT",
            content_hash="sha256:abc",
            page_hash="0123456789abcdef",
            status_code=200,
        )

        statement = session.execute.await_args.args[0]
        compiled = statement.compile(dialect=postgresql.dialect())
        self.assertIn("ON CONFLICT (url_hash) DO UPDATE", str(compiled))
        self.assertIn('"v2"', compiled.params.values())
        self.assertIn("sha256:abc", compiled.params.values())
        session.flush.assert_awaited_once()

    async def test_record_not_modified_only_refreshes_validator_check_state(self):
        session = AsyncMock()
        session.execute.return_value = MagicMock()
        repository = CrawledUrlRepository(session)

        await repository.record_not_modified(
            url="https://huce.edu.vn/news",
            final_url="https://huce.edu.vn/news",
            etag='"v2"',
            last_modified=None,
        )

        statement = session.execute.await_args.args[0]
        compiled = statement.compile(dialect=postgresql.dialect())
        sql = str(compiled)
        self.assertIn("UPDATE crawled_urls", sql)
        self.assertIn("coalesce", sql.lower())
        self.assertNotIn("content_hash =", sql)
        self.assertNotIn("page_hash =", sql)
        session.flush.assert_awaited_once()
