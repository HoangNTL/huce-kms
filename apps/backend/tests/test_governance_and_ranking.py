import unittest
from uuid import uuid4

from api.schemas.rag import SearchResultItem
from api.services.rag.ingestion import DocumentIngestionPipeline
from api.services.rag.parser import DocumentParser
from api.services.rag.patterns import extract_admin_metadata
from api.services.rag.retriever import HybridRetriever
from api.services.rag.service import RAGService


class TestGovernanceAndRanking(unittest.TestCase):
    """Unit tests for Phase 3 (metadata/chunk_type) and Phase 4 (deprecated RRF penalty & LLM label)."""

    @staticmethod
    def _item(title: str, score: float, metadata: dict, content: str = "Nội dung quy chế") -> SearchResultItem:
        return SearchResultItem(
            id=str(uuid4()),
            document_id=uuid4(),
            title=title,
            category_id=None,
            page_number=1,
            page_start=1,
            page_end=1,
            chunk_index=0,
            score=score,
            context=title,
            metadata=metadata,
            content=content,
        )

    def test_deprecated_penalized_for_general_query_but_not_explicit_old_query(self):
        old_item = self._item(
            title="Quy chế đào tạo 43 (QĐ 33/2016 - Bản cũ)",
            score=0.88,
            metadata={"is_deprecated": True, "years": ["2016"], "doc_number": "33/2016", "chunk_type": "body"},
        )
        new_item = self._item(
            title="Quy chế đào tạo trình độ Đại học (QĐ 1053)",
            score=0.84,
            metadata={"is_deprecated": False, "years": ["2022"], "doc_number": "1053/QĐ-ĐHXDHN", "chunk_type": "body"},
        )

        # General query: new regulation must outrank deprecated regulation
        ranked_general = HybridRetriever.fuse_hybrid_results(
            dense_items=[old_item, new_item],
            lexical_rows=[],
            query="Điều kiện cảnh báo học tập đối với sinh viên đại học là gì?",
        )
        self.assertIn("QĐ 1053", ranked_general[0].title)

        # Explicit historical query: deprecated regulation keeps full rank
        ranked_explicit = HybridRetriever.fuse_hybrid_results(
            dense_items=[old_item, new_item],
            lexical_rows=[],
            query="Theo QĐ 33/2016 quy chế đào tạo 43 điều kiện cảnh báo học tập là gì?",
        )
        self.assertIn("QĐ 33/2016", ranked_explicit[0].title)

    def test_academic_year_query_does_not_unpenalize_adjacent_deprecated_year(self):
        old_sched = self._item(
            title="Kế hoạch khung năm học 2025-2026 (Bản cũ)",
            score=0.88,
            metadata={
                "is_deprecated": True,
                "academic_years": ["2025-2026"],
                "years": ["2025", "2026"],
                "chunk_type": "table",
            },
        )
        new_sched = self._item(
            title="Kế hoạch giảng dạy & học tập năm học 2026-2027",
            score=0.84,
            metadata={
                "is_deprecated": False,
                "academic_years": ["2026-2027"],
                "years": ["2026", "2027"],
                "chunk_type": "table",
            },
        )

        # Query 2026-2027: 2025-2026 (Bản cũ) must stay penalized despite shared '2026'
        ranked_2627 = HybridRetriever.fuse_hybrid_results(
            dense_items=[old_sched, new_sched],
            lexical_rows=[],
            query="Lịch bảo vệ đồ án năm học 2026-2027 là khi nào?",
        )
        self.assertIn("2026-2027", ranked_2627[0].title)
        self.assertLess(ranked_2627[1].score, 0.70)

        # Query 2025-2026: explicitly asks for 2025-2026 -> NOT penalized
        ranked_2526 = HybridRetriever.fuse_hybrid_results(
            dense_items=[old_sched, new_sched],
            lexical_rows=[],
            query="Kế hoạch học tập năm học 2025-2026 bắt đầu khi nào?",
        )
        self.assertIn("2025-2026", ranked_2526[0].title)
        self.assertGreaterEqual(ranked_2526[0].score, 0.85)

        # Query with single calendar year "2026" (no academic year) -> keeps existing behavior
        self.assertTrue(
            HybridRetriever._query_requests_deprecated("Kế hoạch năm 2026 như thế nào?", old_sched)
        )

    def test_body_outranks_preamble_at_equal_score(self):
        preamble_item = self._item(
            title="QĐ 924/QĐ-ĐHXDHN: Mức thu học phí 2026-2027",
            score=0.85,
            metadata={"chunk_type": "preamble"},
        )
        body_item = self._item(
            title="QĐ 924/QĐ-ĐHXDHN: Mức thu học phí 2026-2027",
            score=0.85,
            metadata={"chunk_type": "body"},
        )
        ranked = HybridRetriever.fuse_hybrid_results(
            dense_items=[preamble_item, body_item],
            lexical_rows=[],
            query="Mức thu học phí 2026-2027 là bao nhiêu?",
        )
        self.assertEqual(ranked[0].metadata["chunk_type"], "body")

    def test_appendix_form_and_toc_penalized_against_body(self):
        form_item = self._item(
            title="Quy chế đào tạo Tiến sĩ (Cập nhật QĐ 771)",
            score=0.85,
            metadata={"chunk_type": "appendix_form"},
        )
        body_item = self._item(
            title="Quy chế đào tạo Tiến sĩ (Cập nhật QĐ 771)",
            score=0.82,
            metadata={"chunk_type": "body"},
        )
        toc_item = self._item(
            title="Mô tả học phần K70",
            score=0.86,
            metadata={"chunk_type": "toc"},
        )

        ranked = HybridRetriever.fuse_hybrid_results(
            dense_items=[toc_item, form_item, body_item],
            lexical_rows=[],
            query="Điều kiện bảo vệ luận án tiến sĩ là gì?",
        )
        self.assertEqual(ranked[0].metadata["chunk_type"], "body")
        self.assertEqual(ranked[-1].metadata["chunk_type"], "toc")

        # When query asks for a template/form, appendix_form is not penalized
        ranked_form = HybridRetriever.fuse_hybrid_results(
            dense_items=[form_item, body_item],
            lexical_rows=[],
            query="Cho tôi mẫu kế hoạch học tập nghiên cứu sinh tiến sĩ",
        )
        self.assertEqual(ranked_form[0].metadata["chunk_type"], "appendix_form")

    def test_llm_context_labels_deprecated_chunks(self):
        rag = RAGService(enable_hybrid=False)
        dep = self._item(
            title="Quy chế đào tạo 43 (QĐ 33/2016 - Bản cũ)",
            score=0.75,
            metadata={"is_deprecated": True},
        )
        ctx, _ = rag._build_context_and_sources([dep])
        self.assertIn("(đã hết hiệu lực)", ctx)

    def test_classify_chunk_type_and_extract_doc_number_from_title(self):
        self.assertEqual(
            DocumentIngestionPipeline.extract_doc_number_from_title("TB 400/TB-ĐHXDHN: ĐK học phần HK II 2026-2027"),
            "400/TB-ĐHXDHN",
        )
        self.assertEqual(
            DocumentIngestionPipeline.classify_chunk_type(
                content="Phụ lục 1\nMẪU KẾ HOẠCH HỌC TẬP NGHIÊN CỨU",
                context="Quy chế Tiến sĩ > Phụ lục 1: MẪU KẾ HOẠCH HỌC TẬP",
                meta={"appendix_no": "1", "article_title": "MẪU KẾ HOẠCH HỌC TẬP"},
            ),
            "appendix_form",
        )
        self.assertEqual(
            DocumentIngestionPipeline.classify_chunk_type(
                content="Phụ lục 1\nQUY TRÌNH ĐĂNG KÝ HỌC TẬP CỦA SINH VIÊN",
                context="QĐ 1053 > Phụ lục 1: QUY TRÌNH ĐĂNG KÝ HỌC TẬP",
                meta={"appendix_no": "1", "article_title": "QUY TRÌNH ĐĂNG KÝ HỌC TẬP"},
            ),
            "body",
        )

    def test_patch_header_stamps_fills_blank_number_and_day(self):
        raw = "TRƯỜNG ĐẠI HỌC XÂY DỰNG HÀ NỘI\nSố: /TB-ĐHXDHN\nHà Nội, ngày tháng 11 năm 2026\nTHÔNG BÁO"
        hdr_ocr = "Số: 400 /TB-ĐHXDHN\nHà Nội, ngày 10 tháng 11 năm 2026"
        patched = DocumentParser._patch_header_stamps(raw, hdr_ocr)
        self.assertIn("Số: 400/TB-ĐHXDHN", patched)
        self.assertIn("ngày 10 tháng 11 năm 2026", patched)

    def test_extract_admin_metadata_normalizes_number_and_date(self):
        meta = extract_admin_metadata("Số: 924 / QĐ-ĐHXDHN\nHà Nội, ngày 6 tháng 6 năm 2026")
        self.assertEqual(meta, {"doc_number": "924/QĐ-ĐHXDHN", "issued_date": "06/06/2026"})
        # Blank stamped number ('Số: /TB-ĐHXDHN') must not be returned as a valid doc_number
        blank_meta = extract_admin_metadata("Số: /TB-ĐHXDHN\nHà Nội, ngày tháng 11 năm 2026")
        self.assertEqual(blank_meta, {})


if __name__ == "__main__":
    unittest.main()
