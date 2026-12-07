import unittest
from unittest.mock import AsyncMock, MagicMock

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex

from api.models.crawl_session import CrawlSession
from api.repositories.crawl_queue_item import CrawlQueueItemRepository
from api.services.crawler.discovery.schemas import DiscoveredItem


class TestCrawlQueueItemRepository(unittest.IsolatedAsyncioTestCase):
    async def test_discovered_batch_upserts_normalized_urls(self):
        session = AsyncMock()
        session.execute.return_value = MagicMock(rowcount=1)
        repository = CrawlQueueItemRepository(session)

        inserted = await repository.save_discovered_batch(
            batch_key="discovered_batch.json",
            source_url="https://huce.edu.vn/news",
            items=[
                DiscoveredItem(
                    url="https://huce.edu.vn/notice?utm_source=mail",
                    title="Notice",
                ),
                DiscoveredItem(
                    url="https://huce.edu.vn/notice",
                    title="Duplicate",
                ),
            ],
        )

        self.assertEqual(inserted, 1)
        statement = session.execute.await_args.args[0]
        sql = str(statement.compile(dialect=postgresql.dialect()))
        params = statement.compile(dialect=postgresql.dialect()).params
        self.assertIn("ON CONFLICT (url_hash) DO UPDATE", sql)
        self.assertIn("CAST(", sql)
        self.assertIn("AS SMALLINT", sql)
        self.assertEqual(
            sum(value == "https://huce.edu.vn/notice" for value in params.values()),
            1,
        )
        session.flush.assert_awaited_once()

    async def test_discovered_batch_preserves_non_pending_status_sets_updated_at_and_truncates_strings(self):
        session = AsyncMock()
        session.execute.return_value = MagicMock(rowcount=1)
        repository = CrawlQueueItemRepository(session)

        long_url = "https://huce.edu.vn/notice/" + ("a" * 1200)
        long_source = "https://huce.edu.vn/source/" + ("b" * 1200)
        long_thumb = "https://huce.edu.vn/img/" + ("c" * 1200)
        long_title = "T" * 700
        long_pub = "2026-12-07 " + ("x" * 150)

        await repository.save_discovered_batch(
            batch_key="k" * 150,
            source_url=long_source,
            items=[
                DiscoveredItem(
                    url=long_url,
                    title=long_title,
                    published_at=long_pub,
                    thumbnail_url=long_thumb,
                )
            ],
        )

        statement = session.execute.await_args.args[0]
        compiled = statement.compile(dialect=postgresql.dialect())
        sql = str(compiled)
        params = compiled.params

        self.assertIn("crawl_queue_items.status !=", sql)
        self.assertIn("THEN crawl_queue_items.status", sql)
        self.assertIn("THEN crawl_queue_items.approved_at", sql)
        self.assertIn("updated_at =", sql)

        self.assertEqual(params["batch_key_m0"], "k" * 100)
        self.assertEqual(len(params["source_url_m0"]), 1000)
        self.assertEqual(len(params["url_m0"]), 1000)
        self.assertEqual(len(params["normalized_url_m0"]), 1000)
        self.assertEqual(len(params["title_m0"]), 500)
        self.assertEqual(len(params["published_at_m0"]), 100)
        self.assertEqual(len(params["thumbnail_url_m0"]), 1000)

    def test_active_session_index_covers_pending_and_running_statuses(self):
        index = next(
            index
            for index in CrawlSession.__table__.indexes
            if index.name == "uq_crawl_sessions_single_active"
        )
        ddl = str(CreateIndex(index).compile(dialect=postgresql.dialect()))

        self.assertIn("CREATE UNIQUE INDEX", ddl)
        self.assertIn("((1))", ddl)
        self.assertIn("WHERE status IN (0, 1)", ddl)
