import unittest

from api.services.rag.chunker import LegalStructuralChunker, RecursiveTextChunker


class TestRecursiveAndPostprocess(unittest.TestCase):
    """Unit tests for Phase 2: RecursiveTextChunker table/section handling & postprocessing."""

    def test_recursive_keeps_markdown_table_intact_and_repeats_header_when_split(self):
        header = "| TT | THỜI GIAN ĐĂNG KÝ | ĐỐI TƯỢNG | THỜI GIAN THU HỌC PHÍ |\n| --- | --- | --- | --- |"
        rows = [
            f"| {i} | 8h00 ngày {10+i}/11/2026 đến 12h00 ngày {12+i}/11/2026 | Sinh viên khóa K{65+i} ngành Xây dựng | Ngày {15+i}/11/2026 đến 14h ngày {20+i}/11/2026 |"
            for i in range(1, 9)
        ]
        pages = [
            {
                "page_number": 1,
                "text": (
                    "THÔNG BÁO ĐĂNG KÝ HỌC PHẦN\n\n"
                    "1. Sinh viên tra cứu thời khóa biểu theo lịch sau:\n\n"
                    + header
                    + "\n"
                    + "\n".join(rows)
                    + "\n\n2. Sinh viên khối lớp Anh ngữ chỉ được đăng ký đúng lớp tương ứng."
                ),
            }
        ]

        chunker = RecursiveTextChunker(chunk_size=450, chunk_overlap=120, document_title="TB 400")
        chunks = chunker.chunk_pages(pages)
        table_chunks = [c for c in chunks if c["metadata"].get("chunk_type") == "table"]
        self.assertGreaterEqual(len(table_chunks), 2)
        for tc in table_chunks:
            lines = tc["content"].strip().split("\n")
            self.assertTrue(lines[0].startswith("| TT |"), f"Missing repeated header: {lines[0]}")
            self.assertIn("---", lines[1])

        # Ensure prose chunk after table does NOT start with a broken table pipe fragment
        prose_after = [c for c in chunks if "khối lớp Anh ngữ" in c["content"]]
        self.assertEqual(len(prose_after), 1)
        self.assertFalse(prose_after[0]["content"].startswith("|"))
        self.assertNotIn("2026 |", prose_after[0]["content"].split("\n")[0])

    def test_postprocess_drops_placeholders_and_duplicates_and_merges_tiny_heading(self):
        pages = [
            {
                "page_number": 1,
                "text": (
                    "QUYẾT ĐỊNH\nSố: 771/QĐ-ĐHXDHN\nHà Nội, ngày 10 tháng 10 năm 2023\n\n"
                    "Điều 1. Ban hành Quy chế đào tạo Tiến sĩ.\n"
                    "Điều 2. Quyết định này có hiệu lực thi hành từ ngày ký.\n"
                    "Điều 2. Quyết định này có hiệu lực thi hành từ ngày ký.\n\n"
                    "Chương I: QUY ĐỊNH CHUNG\n"
                    "Điều 3. Phạm vi điều chỉnh\n"
                    "Quy chế này quy định về tổ chức đào tạo trình độ tiến sĩ tại Trường Đại học Xây dựng Hà Nội "
                    "bao gồm tuyển sinh, chương trình đào tạo, luận án và đánh giá luận án.\n\n"
                    "Chương IV\n"
                    "ĐIỀU KHOẢN THI HÀNH\n\n"
                    "Điều 20. Tổ chức thực hiện\n"
                    "Trưởng các đơn vị và nghiên cứu sinh chịu trách nhiệm thi hành quy chế này theo quy định hiện hành.\n\n"
                    "Chương 1: xx\n"
                    "1.1... xx\n"
                    "1.2... xx\n"
                ),
            }
        ]

        chunker = LegalStructuralChunker(document_title="Quy chế Tiến sĩ", max_chunk_size=1200)
        chunks = chunker.chunk_pages(pages)

        # Placeholder "1.1... xx" must be dropped
        self.assertFalse(any("1.1... xx" in c["content"] for c in chunks))
        # Duplicate enacting clause must appear only once
        joined_all = "\n".join(c["content"] for c in chunks)
        self.assertEqual(joined_all.count("có hiệu lực thi hành từ ngày ký"), 1)
        # Standalone "ĐIỀU KHOẢN THI HÀNH" should be merged, not left as a 19-char orphan chunk
        self.assertFalse(any(c["content"].strip() == "ĐIỀU KHOẢN THI HÀNH" for c in chunks))
        # Substantive articles keep their chapter/article metadata intact
        art3 = next(c for c in chunks if c["metadata"].get("article_no") == 3)
        self.assertIn("Chương I", art3["metadata"].get("chapter", ""))

    def test_strips_ky_dong_dau_signoff_in_legal_and_noi_nhan_in_recursive(self):
        legal_pages = [
            {
                "page_number": 1,
                "text": (
                    "Điều 3: Các ông Trưởng phòng QLĐT, Tài vụ thi hành Quyết định này./.\n\n"
                    "Nơi nhận:\n"
                    "- Ban Giám hiệu (để b/c);\n"
                    "- Như Điều 3;\n"
                    "- Website trường;\n"
                    "- Lưu VT, QLĐT.\n\n"
                    "KT. HIỆU TRƯỞNG\n"
                    "PHÓ HIỆU TRƯỞNG\n"
                    "(Ký, đóng dấu)\n"
                    "PGS.TS Bùi Phú Doanh"
                ),
            }
        ]
        legal_chunks = LegalStructuralChunker(document_title="QĐ 924").chunk_pages(legal_pages)
        self.assertEqual(len(legal_chunks), 1)
        self.assertNotIn("Nơi nhận", legal_chunks[0]["content"])
        self.assertNotIn("Ký, đóng dấu", legal_chunks[0]["content"])
        self.assertNotIn("Bùi Phú Doanh", legal_chunks[0]["content"])

        notice_pages = [
            {
                "page_number": 1,
                "text": (
                    "1. Sinh viên đăng ký học phần theo đúng thời hạn quy định.\n\n"
                    "Nơi nhận:\n- Các Khoa;\n- Lưu VT."
                ),
            }
        ]
        notice_chunks = RecursiveTextChunker(document_title="TB 400").chunk_pages(notice_pages)
        self.assertEqual(len(notice_chunks), 1)
        self.assertNotIn("Nơi nhận", notice_chunks[0]["content"])


if __name__ == "__main__":
    unittest.main()
