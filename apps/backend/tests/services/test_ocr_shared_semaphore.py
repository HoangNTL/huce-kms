import asyncio
import unittest

from api.services.ai.interfaces.ocr import BaseOCRProvider
from api.services.ai.managers.ocr_manager import VisionOCRManager


class _SlowTrackingOCRProvider(BaseOCRProvider):
    provider_name = "mock_ocr"

    def __init__(self, delay: float = 0.05):
        self.delay = delay
        self.current_active = 0
        self.peak_active = 0

    def is_available(self) -> bool:
        return True

    async def extract_text(
        self,
        image_bytes: bytes,
        mime_type: str,
        prompt: str,
        allow_empty: bool = True,
    ) -> str:
        self.current_active += 1
        self.peak_active = max(self.peak_active, self.current_active)
        try:
            await asyncio.sleep(self.delay)
            return f"ok:{len(image_bytes)}"
        finally:
            self.current_active -= 1


class TestOCRSharedSemaphore(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_batches_share_process_wide_semaphore(self):
        provider = _SlowTrackingOCRProvider(delay=0.05)
        manager = VisionOCRManager(
            providers=[provider],
            provider_order=["mock_ocr"],
            max_retries_per_provider=1,
            max_concurrency=2,
        )

        batch_a = [(f"a-{i}", b"img-a") for i in range(4)]
        batch_b = [(f"b-{i}", b"img-b") for i in range(4)]

        # Run two batches AND a direct single-image call concurrently
        res_a, res_b, res_single = await asyncio.gather(
            manager.ocr_images_batch(batch_a),
            manager.ocr_images_batch(batch_b),
            manager.ocr_image_bytes(b"img-single", context_label="single"),
        )

        self.assertEqual(len(res_a), 4)
        self.assertEqual(len(res_b), 4)
        self.assertEqual(res_single, "ok:10")
        self.assertLessEqual(provider.peak_active, 2)
        self.assertEqual(provider.current_active, 0)


if __name__ == "__main__":
    unittest.main()
