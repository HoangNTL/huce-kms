import unittest
from uuid import UUID

from api.schemas.rag import SearchResultItem
from api.services.rag.retriever import (
    HybridRetriever,
    RankingContext,
    apply_chunk_type_rule,
    apply_deprecated_rule,
    apply_postgrad_rule,
    apply_scope_rule,
)


def _mk_item(cid: str, title: str, score: float, meta: dict, content: str = "Nội dung quy định") -> SearchResultItem:
    return SearchResultItem(
        id=cid,
        document_id=UUID("018e3a2b-7c10-7b56-8a5e-851944621ef0"),
        title=title,
        page_number=1,
        page_start=1,
        page_end=1,
        chunk_index=0,
        score=score,
        metadata=meta,
        content=content,
    )


class TestRankingRulesGolden(unittest.TestCase):
    """Golden characterization test for HybridRetriever.fuse_hybrid_results()."""

    def test_golden_snapshot_triggers_every_ranking_rule(self):
        doc = UUID("018e3a2b-7c10-7b56-8a5e-851944621ef0")
        dense = [
            _mk_item("c-body-k68", "Quy chế đào tạo ĐH K68 2025-2026", 0.85, {"cohorts": ["K68"], "academic_years": ["2025-2026"], "chunk_type": "body"}),
            _mk_item("c-deprecated", "Quy chế đào tạo 43 (QĐ 33/2016 - Bản cũ)", 0.88, {"is_deprecated": True, "years": ["2016"], "chunk_type": "body"}),
            _mk_item("c-toc", "Mục lục quy chế đào tạo K68", 0.84, {"cohorts": ["K68"], "chunk_type": "toc"}),
            _mk_item("c-preamble", "Quyết định ban hành học phí K68", 0.83, {"cohorts": ["K68"], "chunk_type": "preamble"}),
            _mk_item("c-form", "Mẫu đơn xin nghỉ học K68", 0.82, {"cohorts": ["K68"], "chunk_type": "appendix_form"}),
            _mk_item("c-postgrad", "Quy chế đào tạo Tiến sĩ (QĐ 771)", 0.86, {"chunk_type": "body"}),
            _mk_item("c-wrong-cohort", "Quy chế đào tạo ĐH K65 2022-2023", 0.81, {"cohorts": ["K65"], "academic_years": ["2022-2023"], "chunk_type": "body"}),
        ]
        lexical = [
            {
                "id": "c-body-k68",
                "document_id": doc,
                "title": "Quy chế đào tạo ĐH K68 2025-2026",
                "category_id": None,
                "page_number": 1,
                "page_start": 1,
                "page_end": 1,
                "chunk_index": 0,
                "context": None,
                "metadata": {"cohorts": ["K68"], "academic_years": ["2025-2026"], "chunk_type": "body"},
                "content": "Nội dung",
                "lexical_score": 1.2,
                "exact_match": True,
            },
            {
                "id": "c-lex-only",
                "document_id": doc,
                "title": "Thông báo K68 2025-2026",
                "category_id": None,
                "page_number": 2,
                "page_start": 2,
                "page_end": 2,
                "chunk_index": 1,
                "context": None,
                "metadata": {"cohorts": ["K68"], "academic_years": ["2025-2026"], "chunk_type": "body"},
                "content": "Thông báo chính thức",
                "lexical_score": 0.9,
                "exact_match": True,
            },
        ]

        out = HybridRetriever.fuse_hybrid_results(
            dense,
            lexical,
            query="Quy định học tập sinh viên K68 năm học 2025-2026 là gì?",
        )
        actual = [
            (
                x.id,
                x.score,
                x.metadata["retrieval_trace"]["rrf_score"],
                x.metadata["retrieval_trace"]["penalties"],
            )
            for x in out
        ]
        expected = [
            ("c-body-k68", 0.97, 0.040328, []),
            ("c-lex-only", 0.8552, 0.02871, []),
            ("c-form", 0.86, 0.014677, ["appendix_form*0.72"]),
            ("c-postgrad", 0.86, 0.011818, ["postgrad*0.78"]),
            ("c-wrong-cohort", 0.78, 0.008925, []),
            ("c-preamble", 0.87, 0.00825, ["preamble*0.4"]),
            ("c-toc", 0.88, 0.007306, ["toc*0.35"]),
            ("c-deprecated", 0.264, 0.004839, ["deprecated*0.3"]),
        ]
        self.assertEqual(actual, expected)


class TestIndividualRankingRules(unittest.TestCase):
    """Isolated unit tests for each ranking rule (triggers vs does not trigger)."""

    @staticmethod
    def _ctx(**overrides) -> RankingContext:
        defaults = dict(
            query="Quy định đào tạo đại học",
            q_cohorts=set(),
            q_ays=set(),
            q_years=set(),
            wants_form=False,
            wants_postgrad=False,
            has_non_postgrad=True,
            deprecated_factor=0.30,
            appendix_form_factor=0.72,
            preamble_factor=0.40,
            toc_factor=0.35,
            postgrad_factor=0.78,
        )
        defaults.update(overrides)
        return RankingContext(**defaults)

    @staticmethod
    def _entry(item: SearchResultItem, rrf: float = 0.02) -> dict:
        return {"item": item, "rrf": rrf, "scope_delta": 0.0, "deprecated_penalized": False, "penalties": []}

    def test_scope_rule_triggers_and_skips(self):
        item = _mk_item("s1", "Học phí K68", 0.8, {"cohorts": ["K68"]})
        e_hit = self._entry(item)
        apply_scope_rule(e_hit, self._ctx(q_cohorts={"K68"}))
        self.assertGreater(e_hit["rrf"], 0.02)

        e_none = self._entry(item)
        apply_scope_rule(e_none, self._ctx())
        self.assertEqual(e_none["rrf"], 0.02)

    def test_deprecated_rule_triggers_and_skips(self):
        dep_item = _mk_item("d1", "QĐ 33/2016", 0.8, {"is_deprecated": True, "doc_number": "33/2016"})
        e_pen = self._entry(dep_item)
        apply_deprecated_rule(e_pen, self._ctx(query="Cảnh báo học tập"))
        self.assertTrue(e_pen["deprecated_penalized"])
        self.assertAlmostEqual(e_pen["rrf"], 0.006)

        e_explicit = self._entry(dep_item)
        apply_deprecated_rule(e_explicit, self._ctx(query="Theo QĐ 33/2016 cảnh báo học tập"))
        self.assertFalse(e_explicit["deprecated_penalized"])
        self.assertEqual(e_explicit["rrf"], 0.02)

    def test_chunk_type_rule_triggers_and_skips(self):
        form_item = _mk_item("f1", "Mẫu đơn", 0.8, {"chunk_type": "appendix_form"})
        e_pen = self._entry(form_item)
        apply_chunk_type_rule(e_pen, self._ctx(wants_form=False))
        self.assertAlmostEqual(e_pen["rrf"], 0.02 * 0.72)

        e_wanted = self._entry(form_item)
        apply_chunk_type_rule(e_wanted, self._ctx(wants_form=True))
        self.assertEqual(e_wanted["rrf"], 0.02)

    def test_postgrad_rule_triggers_and_skips(self):
        phd_item = _mk_item("p1", "Quy chế đào tạo Tiến sĩ (QĐ 771)", 0.8, {"chunk_type": "body"})
        e_pen = self._entry(phd_item)
        apply_postgrad_rule(e_pen, self._ctx(wants_postgrad=False, has_non_postgrad=True))
        self.assertAlmostEqual(e_pen["rrf"], 0.02 * 0.78)

        e_explicit = self._entry(phd_item)
        apply_postgrad_rule(e_explicit, self._ctx(wants_postgrad=True, has_non_postgrad=True))
        self.assertEqual(e_explicit["rrf"], 0.02)


if __name__ == "__main__":
    unittest.main()
