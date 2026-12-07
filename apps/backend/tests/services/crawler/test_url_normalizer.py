import unittest

from api.services.crawler.deduplicator import Deduplicator, canonicalize_url
from api.services.crawler.discovery.schemas import DiscoveredItem, DiscoveryResult
from api.services.crawler.discovery.url_normalizer import UrlNormalizer


class TestUrlNormalizer(unittest.TestCase):
    def setUp(self):
        self.normalizer = UrlNormalizer(allowed_domains=["huce.edu.vn"])

    def test_normalize_valid_relative_url(self):
        res = self.normalizer.normalize("/quy-che-1", base_url="https://ctsv.huce.edu.vn/danh-muc")
        self.assertEqual(res, "https://ctsv.huce.edu.vn/quy-che-1")

    def test_strips_tracking_params_and_fragments(self):
        url = "https://ctsv.huce.edu.vn/thong-bao?utm_source=fb&utm_medium=cpc#section-2"
        res = self.normalizer.normalize(url)
        self.assertEqual(res, "https://ctsv.huce.edu.vn/thong-bao")

    def test_blocks_external_domain(self):
        res = self.normalizer.normalize("https://google.com/search")
        self.assertIsNone(res)

    def test_discovered_item_schema(self):
        item = DiscoveredItem(
            url="https://ctsv.huce.edu.vn/thong-bao-1",
            title="Thông báo học phần",
            published_at="2026-11-10",
        )
        self.assertEqual(item.status, "discovered")
        self.assertEqual(item.title, "Thông báo học phần")

    def test_discovery_result_schema(self):
        res = DiscoveryResult(
            source_url="https://ctsv.huce.edu.vn/danh-muc",
            total_discovered=1,
            items=[
                DiscoveredItem(
                    url="https://ctsv.huce.edu.vn/thong-bao-1",
                    title="Thông báo 1",
                )
            ],
            discovered_at="2026-11-10T12:00:00Z",
        )
        self.assertEqual(res.total_discovered, 1)
        self.assertEqual(len(res.items), 1)

    def test_deduplicator_and_url_normalizer_share_exact_canonicalization(self):
        cases = [
            (
                "HTTPS://CTSV.HUCE.EDU.VN:443/thong-bao/?b=2&utm_source=fb&a=1&FBCLID=xyz#top",
                "https://ctsv.huce.edu.vn/thong-bao?a=1&b=2",
            ),
            (
                "http://huce.edu.vn:80/",
                "http://huce.edu.vn/",
            ),
            (
                "https://portal.huce.edu.vn:8443/dao-tao/?gclid=123&page=2",
                "https://portal.huce.edu.vn:8443/dao-tao?page=2",
            ),
            (
                "https://huce.edu.vn/quy-che/?ref=home&_ga=1.2.3",
                "https://huce.edu.vn/quy-che",
            ),
        ]
        for raw, expected in cases:
            self.assertEqual(canonicalize_url(raw), expected)
            self.assertEqual(Deduplicator.canonicalize_url(raw), expected)
            self.assertEqual(self.normalizer.normalize(raw), expected)

    def test_hash_url_ignores_tracking_params_and_default_port(self):
        h1 = Deduplicator.hash_url("https://huce.edu.vn/thong-bao?id=5")
        h2 = Deduplicator.hash_url("HTTPS://HUCE.EDU.VN:443/thong-bao/?utm_campaign=test&id=5#sec")
        self.assertEqual(h1, h2)
