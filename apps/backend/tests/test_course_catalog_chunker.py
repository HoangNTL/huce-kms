import unittest

from api.services.rag.chunker import CourseCatalogChunker, LegalStructuralChunker, TextChunker


class TestCourseCatalogChunker(unittest.TestCase):
    """Unit tests for CourseCatalogChunker (Phase 1)."""

    def test_detects_and_splits_toc_and_courses(self):
        pages = [
            {
                "page_number": 1,
                "text": (
                    "TRƯỜNG ĐẠI HỌC XÂY DỰNG HÀ NỘI\n"
                    "MÔ TẢ HỌC PHẦN\n\n"
                    "1. [420111], [Triết học Mác - Lê Nin], [3TC - 42 - 6 - 0] ... 5\n"
                    "2. [250101], [Vật lý 1], [3TC - 39 - 12 - 96] ... 6\n"
                    "3. [040213], [Đồ án Kết cấu bê tông cốt thép], [1TC - 6 - 18 - 21]\n... 14\n"
                ),
            },
            {
                "page_number": 5,
                "text": (
                    "1. [420111], [Triết học Mác - Lê Nin], [3TC - 42 - 6 - 0]\n\n"
                    "Là một trong những môn học bắt buộc trong chương trình bậc đại học.\n\n"
                    "2. [250101], [Vật lý 1], [3TC - 39 - 12 - 96]\n\n"
                    "Học phần Vật lý 1 cung cấp kiến thức nền tảng về cơ học và nhiệt học.\n\n"
                    "3. [040213], [Đồ án Kết cấu bê tông cốt thép], [1TC - 6 - 18 - 21]\n\n"
                    "Học phần Đồ án kết cấu nhà bê tông cốt thép là học phần bắt buộc."
                ),
            },
        ]

        # Auto-detected through LegalStructuralChunker default path
        chunks = TextChunker.chunk_with_strategy(
            pages=pages,
            strategy="legal_structural",
            document_title="Mô tả học phần CTĐT XDDD&CN từ K70",
        )

        # 1 TOC chunk + 3 course body chunks
        self.assertEqual(len(chunks), 4)
        self.assertEqual(chunks[0]["metadata"]["chunk_type"], "toc")
        self.assertIn("Mục lục", chunks[0]["context"])

        body_chunks = [c for c in chunks if c["metadata"]["chunk_type"] == "body"]
        self.assertEqual(len(body_chunks), 3)

        expected_labels = [
            "[420111] Triết học Mác - Lê Nin",
            "[250101] Vật lý 1",
            "[040213] Đồ án Kết cấu bê tông cốt thép",
        ]
        for chunk, label in zip(body_chunks, expected_labels, strict=True):
            self.assertIn(label, chunk["context"])
            self.assertFalse(chunk["content"][0].islower(), f"Mid-sentence start: {chunk['content'][:40]}")

    def test_splits_long_course_at_sentence_boundary_preserving_context(self):
        long_sentence = (
            "Học phần cung cấp kiến thức chuyên sâu về thiết kế kết cấu bê tông cốt thép toàn khối "
            "cho nhà nhiều tầng chịu tải trọng đứng và tải trọng ngang theo tiêu chuẩn Việt Nam hiện hành."
        )
        # Repeat enough sentences to exceed 600 tokens / 1600 chars
        long_desc = " ".join([long_sentence] * 14)
        pages = [
            {
                "page_number": 10,
                "text": (
                    "1. [040213], [Đồ án Kết cấu bê tông cốt thép], [1TC - 6 - 18 - 21]\n\n"
                    f"{long_desc}\n\n"
                    "2. [030211], [Cơ học kết cấu 1], [3TC - 42 - 6 - 90]\n\n"
                    "Học phần Cơ học kết cấu 1 trình bày phương pháp phân tích hệ tĩnh định.\n\n"
                    "3. [510201], [Pháp luật đại cương], [3TC - 45 - 0 - 105]\n\n"
                    "Học phần trang bị kiến thức cơ bản về nhà nước và pháp luật."
                ),
            }
        ]

        chunker = CourseCatalogChunker(
            document_title="Mô tả học phần K70",
            max_chunk_size=1200,
            max_tokens=300,
        )
        chunks = chunker.chunk_pages(pages)
        btct_chunks = [c for c in chunks if c["metadata"].get("course_code") == "040213"]
        self.assertGreaterEqual(len(btct_chunks), 2)
        for c in btct_chunks:
            self.assertIn("[040213] Đồ án Kết cấu bê tông cốt thép", c["context"])
            self.assertFalse(c["content"][0].islower())
            self.assertLessEqual(c["token_count"], 350)

    def test_does_not_affect_legal_documents(self):
        pages = [
            {
                "page_number": 1,
                "text": "Chương I: QUY ĐỊNH CHUNG\nĐiều 1. Phạm vi điều chỉnh\n1. Quy chế áp dụng cho sinh viên.",
            }
        ]
        chunks = LegalStructuralChunker(document_title="Quy chế mẫu").chunk_pages(pages)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]["metadata"]["article_no"], 1)

    def test_toc_only_document_falls_back_to_recursive_preserving_all_entries(self):
        toc_lines = [
            f"{i}. [{420100 + i}], [Học phần chuyên ngành xây dựng số {i}], [3TC - 45 - 0 - 90] ... {i + 4}"
            for i in range(1, 45)
        ]
        pages = [{"page_number": 1, "text": "\n\n".join(toc_lines)}]
        self.assertTrue(CourseCatalogChunker.has_course_catalog_structure(pages))

        chunks = CourseCatalogChunker(document_title="Mục lục HP", max_chunk_size=600).chunk_pages(pages)
        self.assertGreater(len(chunks), 2)
        combined = "\n".join(c["content"] for c in chunks)
        self.assertIn("[420101]", combined)
        self.assertIn("[420144]", combined)


if __name__ == "__main__":
    unittest.main()
