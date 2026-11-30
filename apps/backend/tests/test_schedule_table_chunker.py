import unittest

from api.services.rag.chunker import ScheduleTableChunker, TextChunker


class TestScheduleTableChunker(unittest.TestCase):
    """Unit tests for Phase 5: ScheduleTableChunker (wide A0 Gantt & normalized Excel/MD)."""

    def test_wide_gantt_fill_down_cohort_and_compress_events(self):
        week_nums = " | ".join(str(i) for i in range(1, 21))
        seps = " | ".join(["---"] * 20)
        # Row 1 has explicit K69, Row 2 has empty KHÓA (merged vertically) -> must inherit K69
        row1_cells = [""] * 20
        row1_cells[17] = "T"
        row1_cells[18] = "T"
        row1_cells[19] = "Z"

        row2_cells = [""] * 20
        row2_cells[15] = "-"
        row2_cells[18] = "T"
        row2_cells[19] = "Z"

        table_md = "\n".join([
            "KẾ HOẠCH GIẢNG DẠY VÀ HỌC TẬP NĂM HỌC 2026-2027",
            "K67, K68, K69, K70, K71",
            "",
            f"| KHÓA | NGÀNH / CHUYÊN NGÀNH | Tuần | {week_nums} |",
            f"| --- | --- | --- | {seps} |",
            f"| **K69** | Xây dựng dân dụng | | {' | '.join(row1_cells)} |",
            f"| | Kinh tế quản lý đô thị | | {' | '.join(row2_cells)} |",
            "",
            "Ghi chú các ký hiệu:",
            "- T: Thi hết HP",
            "- Z: Dự trữ",
            "- -: Học online",
        ])

        chunks = TextChunker.chunk_with_strategy(
            pages=[{"page_number": 1, "text": table_md}],
            strategy="legal_structural",
            document_title="Kế hoạch giảng dạy & học tập năm học 2026-2027",
        )

        # Should produce 1 cohort table chunk (K69) + 1 footer notes chunk
        table_chunks = [c for c in chunks if c["metadata"].get("chunk_type") == "table"]
        self.assertEqual(len(table_chunks), 1)
        k69 = table_chunks[0]
        self.assertEqual(k69["metadata"]["cohorts"], ["K69"])
        self.assertIn("Kinh tế quản lý đô thị", k69["content"])
        self.assertIn("Khóa K69", k69["content"])
        self.assertIn("Thi hết HP", k69["content"])
        self.assertNotIn("| | | |", k69["content"])
        self.assertLessEqual(k69["token_count"], 450)

    def test_normalized_excel_markdown_schedule_importer(self):
        md = (
            "KẾ HOẠCH KHUNG NĂM HỌC 2026-2027\n\n"
            "| Khóa | Ngành / Chuyên ngành | HK1 (từ–đến) | Thi HK1 | HK2 (từ–đến) | Thi HK2 |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
            "| K69 | Kinh tế quản lý đô thị | Tuần 1-16 | Tuần 17-19 | Tuần 24-39 | Tuần 40-42 |\n"
            "| | Xây dựng dân dụng | Tuần 1-16 | Tuần 17-19 | Tuần 24-39 | Tuần 40-42 |\n"
        )
        self.assertTrue(ScheduleTableChunker.has_schedule_gantt_structure([{"page_number": 1, "text": md}]))
        chunks = ScheduleTableChunker(document_title="Kế hoạch khung 2026-2027").chunk_pages(
            [{"page_number": 1, "text": md}]
        )
        table_chunks = [c for c in chunks if c["metadata"].get("chunk_type") == "table"]
        self.assertEqual(len(table_chunks), 1)
        self.assertEqual(table_chunks[0]["metadata"]["cohorts"], ["K69"])
        self.assertIn("Thi HK1: Tuần 17-19", table_chunks[0]["content"])
        self.assertIn("Xây dựng dân dụng", table_chunks[0]["content"])


if __name__ == "__main__":
    unittest.main()
