import unittest
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4


class TestCrawlSessionRepositoryInterface(unittest.TestCase):
    def test_repo_has_methods(self):
        from api.repositories.crawl_session import CrawlSessionRepository
        self.assertTrue(hasattr(CrawlSessionRepository, "create_session"))
        self.assertTrue(hasattr(CrawlSessionRepository, "increment_progress"))
        self.assertTrue(hasattr(CrawlSessionRepository, "save_item_result"))
        self.assertTrue(hasattr(CrawlSessionRepository, "complete_session"))
        self.assertTrue(hasattr(CrawlSessionRepository, "get_active_session"))
        self.assertTrue(hasattr(CrawlSessionRepository, "get_by_session_id_str"))
        self.assertTrue(hasattr(CrawlSessionRepository, "list_sessions"))
        self.assertTrue(hasattr(CrawlSessionRepository, "recover_interrupted_sessions"))
        self.assertTrue(hasattr(CrawlSessionRepository, "start_ingestion"))
        self.assertTrue(hasattr(CrawlSessionRepository, "complete_ingestion"))
        self.assertTrue(hasattr(CrawlSessionRepository, "recover_interrupted_ingestions"))

class TestCrawlSessionRepositorySaveItem(unittest.IsolatedAsyncioTestCase):
    async def test_start_ingestion_claims_session_only_when_not_already_running(self):
        from api.repositories.crawl_session import CrawlSessionRepository

        mock_session = AsyncMock()
        mock_session.execute.return_value.rowcount = 1
        repo = CrawlSessionRepository(mock_session)

        self.assertTrue(await repo.start_ingestion("batch_test"))
        mock_session.commit.assert_awaited_once()

        mock_session.execute.return_value.rowcount = 0
        self.assertFalse(await repo.start_ingestion("batch_test"))

    async def test_recover_interrupted_ingestions_reports_recovered_rows(self):
        from api.repositories.crawl_session import CrawlSessionRepository

        mock_session = AsyncMock()
        mock_session.execute.return_value.rowcount = 2

        recovered = await CrawlSessionRepository.recover_interrupted_ingestions(
            session=mock_session,
        )

        self.assertEqual(recovered, 2)

    async def test_save_item_result_extracts_page_hash_from_artifact_dir(self):
        from api.repositories.crawl_session import CrawlSessionRepository

        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        repo = CrawlSessionRepository(mock_session)

        item = await repo.save_item_result(
            session_id_str="batch_test",
            item_dict={
                "url": "https://huce.edu.vn/bai-viet",
                "title": "Test",
                "status": "success",
                "artifact_dir": "/tmp/crawled/pages/deadbeef12345678",
            },
            session_id_uuid=uuid4(),
        )

        self.assertIsNotNone(item)
        self.assertEqual(item.page_hash, "deadbeef12345678")
        mock_session.add.assert_called_once()
        mock_session.commit.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
