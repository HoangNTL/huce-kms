import unittest
from uuid import UUID

from api.repositories.document_chunk import build_tsquery, extract_lexical_terms
from api.schemas.rag import SearchResultItem
from api.services.rag.patterns import (
    expand_abbreviations_for_embedding,
    extract_scope_metadata,
    get_abbreviation_expansions,
)
from api.services.rag.retriever import HybridRetriever


class TestHybridSearch(unittest.TestCase):
    """Unit tests for lexical query extraction and RRF hybrid fusion."""

    def test_extract_lexical_terms_preserves_codes_and_strips_stopwords(self):
        tokens, exact = extract_lexical_terms(
            "Theo QĐ 1053/QĐ-ĐHXDHN thì Điều 15 về học phần CT101 quy định là gì?"
        )
        self.assertIn("1053", tokens)
        self.assertIn("điều", tokens)
        self.assertIn("15", tokens)
        self.assertIn("ct101", tokens)
        self.assertNotIn("là", tokens)
        self.assertNotIn("gì", tokens)
        self.assertNotIn("theo", tokens)

        self.assertIn("1053/qđ-đhxdhn", exact)
        self.assertIn("điều 15", exact)
        self.assertIn("ct101", exact)

        tsq = build_tsquery(tokens, operator="|")
        self.assertIn("1053", tsq)
        self.assertIn(" | ", tsq)
        self.assertNotIn("?", tsq)
        self.assertNotIn("'", tsq)
        self.assertIn(" & ", build_tsquery(tokens, operator="&"))

        _, short_exact = extract_lexical_terms("Theo QĐ 43 và Quyết định 1486 về học lại")
        self.assertNotIn("43", short_exact)
        self.assertIn("43/", short_exact)
        self.assertIn("qđ 43", short_exact)
        self.assertIn("1486", short_exact)

    def test_fuse_hybrid_results_boosts_dual_and_exact_lexical_matches(self):
        doc_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef0")
        dense_items = [
            SearchResultItem(
                id="chunk-dense-only",
                document_id=doc_id,
                title="Quy chế đào tạo",
                page_number=1,
                page_start=1,
                page_end=1,
                chunk_index=0,
                score=0.78,
                content="Quy định chung về học chế tín chỉ.",
            ),
            SearchResultItem(
                id="chunk-both",
                document_id=doc_id,
                title="Quy chế đào tạo (QĐ 1053)",
                page_number=10,
                page_start=10,
                page_end=10,
                chunk_index=10,
                score=0.72,
                content="Điều 15. Đánh giá kết quả học tập theo QĐ 1053.",
            ),
        ]
        lexical_rows = [
            {
                "id": "chunk-both",
                "document_id": doc_id,
                "title": "Quy chế đào tạo (QĐ 1053)",
                "category_id": None,
                "page_number": 10,
                "page_start": 10,
                "page_end": 10,
                "chunk_index": 10,
                "context": "Quy chế đào tạo > Điều 15",
                "metadata": {"article_no": 15},
                "content": "Điều 15. Đánh giá kết quả học tập theo QĐ 1053.",
                "lexical_score": 1.25,
                "exact_match": True,
            },
            {
                "id": "chunk-exact-lexical",
                "document_id": doc_id,
                "title": "Quy chế đào tạo (QĐ 1053)",
                "category_id": None,
                "page_number": 11,
                "page_start": 11,
                "page_end": 11,
                "chunk_index": 11,
                "context": "Quy chế đào tạo > Điều 15",
                "metadata": {"article_no": 15},
                "content": "Khoản 2 Điều 15 quy định điểm chữ F không đạt.",
                "lexical_score": 0.95,
                "exact_match": True,
            },
            {
                "id": "chunk-weak-noise",
                "document_id": doc_id,
                "title": "Tin tức chung",
                "category_id": None,
                "page_number": 1,
                "page_start": 1,
                "page_end": 1,
                "chunk_index": 0,
                "context": None,
                "metadata": {},
                "content": "Tin vắn học tập.",
                "lexical_score": 0.02,
                "exact_match": False,
            },
        ]

        fused = HybridRetriever.fuse_hybrid_results(dense_items, lexical_rows)
        ids = [item.id for item in fused]

        # Dual-confirmed chunk rises to #1 despite lower raw dense score (0.72 < 0.78)
        self.assertEqual(ids[0], "chunk-both")
        self.assertEqual(fused[0].metadata.get("retrieval_source"), "hybrid")
        self.assertGreater(fused[0].score, 0.72)

        # Exact lexical match not in dense results is admitted with reasonable 0..1 score
        self.assertIn("chunk-exact-lexical", ids)
        exact_item = next(i for i in fused if i.id == "chunk-exact-lexical")
        self.assertEqual(exact_item.metadata.get("retrieval_source"), "lexical")
        self.assertGreaterEqual(exact_item.score, 0.5)
        self.assertLessEqual(exact_item.score, 0.9)

        # Weak noisy lexical-only match is filtered out
        self.assertNotIn("chunk-weak-noise", ids)

    def test_scope_extraction_and_cohort_year_boosting(self):
        scope = extract_scope_metadata("Mức thu học phí đối với sinh viên Khóa 68 (K68) năm học 2025-2026")
        self.assertEqual(scope.get("cohorts"), ["K68"])
        self.assertEqual(scope.get("academic_years"), ["2025-2026"])
        self.assertIn("2025", scope.get("years", []))

        doc_id = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef0")
        old_item = SearchResultItem(
            id="old-k66",
            document_id=doc_id,
            title="Học phí K66 năm học 2023-2024",
            page_number=1,
            page_start=1,
            page_end=1,
            chunk_index=0,
            score=0.76,
            metadata={"cohorts": ["K66"], "academic_years": ["2023-2024"]},
            content="Mức thu học phí áp dụng cho K66 năm học 2023-2024.",
        )
        new_item = SearchResultItem(
            id="new-k68",
            document_id=doc_id,
            title="Học phí K68 năm học 2025-2026",
            page_number=1,
            page_start=1,
            page_end=1,
            chunk_index=0,
            score=0.74,
            metadata={"cohorts": ["K68"], "academic_years": ["2025-2026"]},
            content="Mức thu học phí áp dụng cho K68 năm học 2025-2026.",
        )
        ranked = HybridRetriever.fuse_hybrid_results(
            [old_item, new_item],
            [],
            query="Học phí sinh viên K68 năm học 2025-2026 là bao nhiêu?",
        )
        self.assertEqual(ranked[0].id, "new-k68")
        self.assertGreater(ranked[0].score, ranked[1].score)

        # RRF consensus must still beat lexical-only even when query contains a year
        strong_hybrid_dense = SearchResultItem(
            id="hybrid-k68",
            document_id=doc_id,
            title="Học phí K68 2025-2026",
            page_number=1,
            page_start=1,
            page_end=1,
            chunk_index=0,
            score=0.78,
            metadata={"cohorts": ["K68"], "academic_years": ["2025-2026"]},
            content="Biểu mức thu học phí K68 năm học 2025-2026.",
        )
        lex_rows = [
            {
                "id": "lex-only-k68",
                "document_id": doc_id,
                "title": "Tin vắn K68 2025-2026",
                "category_id": None,
                "page_number": 1,
                "page_start": 1,
                "page_end": 1,
                "chunk_index": 0,
                "context": None,
                "metadata": {"cohorts": ["K68"], "academic_years": ["2025-2026"]},
                "content": "Tin nhắc K68 năm học 2025-2026.",
                "lexical_score": 1.1,
                "exact_match": True,
            },
            {
                "id": "hybrid-k68",
                "document_id": doc_id,
                "title": "Học phí K68 2025-2026",
                "category_id": None,
                "page_number": 1,
                "page_start": 1,
                "page_end": 1,
                "chunk_index": 0,
                "context": None,
                "metadata": {"cohorts": ["K68"], "academic_years": ["2025-2026"]},
                "content": "Biểu mức thu học phí K68 năm học 2025-2026.",
                "lexical_score": 0.9,
                "exact_match": True,
            },
        ]
        rrf_ranked = HybridRetriever.fuse_hybrid_results(
            [strong_hybrid_dense],
            lex_rows,
            query="Học phí K68 năm học 2025-2026",
        )
        self.assertEqual(rrf_ranked[0].id, "hybrid-k68")

    def test_huce_abbreviation_expansion_for_embedding_and_lexical_search(self):
        expanded = expand_abbreviations_for_embedding(
            "Đăng ký ĐATN ở phòng QLĐT cần bao nhiêu TC? Không phải php."
        )
        self.assertIn("ĐATN (Đồ án tốt nghiệp)", expanded)
        self.assertIn("QLĐT (Quản lý đào tạo)", expanded)
        self.assertIn("TC (tín chỉ)", expanded)
        # Must not expand 'hp' inside 'php'
        self.assertIn("php.", expanded)
        self.assertNotIn("học phần", expanded)

        # Already expanded phrase should not duplicate
        already = expand_abbreviations_for_embedding("Phòng QLĐT (Quản lý đào tạo) ở đâu?")
        self.assertEqual(already.count("Quản lý đào tạo"), 1)

        # Forward & reverse lexical expansions
        fwd_tokens, fwd_phrases = get_abbreviation_expansions("Nộp đơn tại phòng CTCT&QLSV")
        self.assertIn("công tác chính trị và quản lý sinh viên", fwd_phrases)
        self.assertIn("chính", fwd_tokens)

        rev_tokens, rev_phrases = get_abbreviation_expansions(
            "Phòng Quản lý đào tạo quy định bao nhiêu tín chỉ?"
        )
        self.assertIn("qlđt", rev_tokens)
        self.assertIn("qlđt", rev_phrases)
        # 2-letter 'tc' is safe as a whole FTS lexeme token, but must not be added to substring exact_phrases
        self.assertIn("tc", rev_tokens)
        self.assertNotIn("tc", rev_phrases)


if __name__ == "__main__":
    unittest.main()
