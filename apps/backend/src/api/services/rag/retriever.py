"""Hybrid semantic + lexical retriever with RRF fusion and governance/scope/chunk-type ranking."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import logging
import re
from typing import Any
from uuid import UUID

from api.core.config import settings
from api.core.database import async_session_factory
from api.core.providers import get_embedding_manager, get_vector_store
from api.repositories.document_chunk import DocumentChunkRepository
from api.schemas.rag import SearchResultItem
from api.services.ai.managers.embedding_manager import EmbeddingManager
from api.services.rag.patterns import (
    detect_language,
    expand_abbreviations_for_embedding,
    extract_scope_metadata,
    get_abbreviation_expansions,
    normalize_query,
)
from api.services.rag.vector_store import QdrantVectorStore

logger = logging.getLogger("huce_kms.rag.retriever")


@dataclass(frozen=True)
class RankingContext:
    """Query signals and governance multipliers passed through the ranking rules pipeline."""

    query: str
    q_cohorts: set[str]
    q_ays: set[str]
    q_years: set[str]
    wants_form: bool
    wants_postgrad: bool
    has_non_postgrad: bool
    deprecated_factor: float
    appendix_form_factor: float
    preamble_factor: float
    toc_factor: float
    postgrad_factor: float


RankingRule = Callable[[dict[str, Any], RankingContext], None]


def apply_scope_rule(entry: dict[str, Any], ctx: RankingContext) -> None:
    """Apply bounded RRF delta for matching or mismatched cohorts/academic years."""
    scope_delta = HybridRetriever._compute_scope_rrf_delta(
        entry["item"], ctx.q_cohorts, ctx.q_ays, ctx.q_years
    )
    entry["rrf"] += scope_delta
    entry["scope_delta"] = scope_delta


def apply_deprecated_rule(entry: dict[str, Any], ctx: RankingContext) -> None:
    """Penalize deprecated regulations unless explicitly requested by the query."""
    item: SearchResultItem = entry["item"]
    meta = item.metadata if isinstance(item.metadata, dict) else {}
    entry["deprecated_penalized"] = False
    if bool(meta.get("is_deprecated")) and not HybridRetriever._query_requests_deprecated(ctx.query, item):
        entry["rrf"] *= ctx.deprecated_factor
        entry["deprecated_penalized"] = True
        entry["penalties"].append(f"deprecated*{ctx.deprecated_factor}")


def apply_chunk_type_rule(entry: dict[str, Any], ctx: RankingContext) -> None:
    """Demote non-body structural chunks (toc, preamble, unrequested appendix_form)."""
    item: SearchResultItem = entry["item"]
    meta = item.metadata if isinstance(item.metadata, dict) else {}
    ctype = meta.get("chunk_type")
    if ctype == "toc":
        entry["rrf"] *= ctx.toc_factor
        entry["penalties"].append(f"toc*{ctx.toc_factor}")
    elif ctype == "appendix_form" and not ctx.wants_form:
        entry["rrf"] *= ctx.appendix_form_factor
        entry["penalties"].append(f"appendix_form*{ctx.appendix_form_factor}")
    elif ctype == "preamble":
        entry["rrf"] *= ctx.preamble_factor
        entry["penalties"].append(f"preamble*{ctx.preamble_factor}")


def apply_postgrad_rule(entry: dict[str, Any], ctx: RankingContext) -> None:
    """Gently demote Master's/PhD regulations on general queries when undergraduate candidates exist."""
    if (
        ctx.query
        and not ctx.wants_postgrad
        and ctx.has_non_postgrad
        and HybridRetriever._is_postgrad_item(entry["item"])
    ):
        entry["rrf"] *= ctx.postgrad_factor
        entry["penalties"].append(f"postgrad*{ctx.postgrad_factor}")


# Ordered ranking pipeline applied sequentially after RRF fusion
RANKING_RULES: tuple[RankingRule, ...] = (
    apply_scope_rule,
    apply_deprecated_rule,
    apply_chunk_type_rule,
    apply_postgrad_rule,
)


class HybridRetriever:
    """Executes dense Qdrant + lexical PostgreSQL search, RRF fusion, and language prioritization."""

    def __init__(
        self,
        embedder: EmbeddingManager | None = None,
        vector_store: QdrantVectorStore | None = None,
        chunk_repo: DocumentChunkRepository | None = None,
        enable_hybrid: bool = True,
    ):
        self.embedder = embedder or get_embedding_manager()
        self.vector_store = vector_store or get_vector_store()
        self.chunk_repo = chunk_repo
        self.enable_hybrid = enable_hybrid

    async def _search_dense(
        self,
        query: str,
        category_id: UUID | None,
        fetch_limit: int,
        score_threshold: float | None,
    ) -> list[SearchResultItem]:
        """Perform dense semantic search via EmbeddingManager + Qdrant."""
        expanded_query = expand_abbreviations_for_embedding(query)
        query_vector = await self.embedder.generate_embedding(expanded_query)
        raw_results = await self.vector_store.search(
            query_vector=query_vector,
            limit=fetch_limit,
            category_id=category_id,
        )

        items: list[SearchResultItem] = []
        for pt in raw_results:
            score = float(pt["score"])
            if score_threshold is not None and score < score_threshold:
                continue

            payload = pt.get("payload", {})
            raw_doc_id = payload.get("document_id")
            doc_uuid = UUID(str(raw_doc_id)) if raw_doc_id else UUID("00000000-0000-0000-0000-000000000000")
            raw_cat_id = payload.get("category_id")
            cat_uuid = UUID(str(raw_cat_id)) if raw_cat_id else None

            p_start = int(payload.get("page_start") or payload.get("page_number", 1))
            p_end = int(payload.get("page_end") or p_start)
            ctx_str = str(payload.get("context") or "").strip() or None
            meta = dict(payload.get("metadata")) if isinstance(payload.get("metadata"), dict) else {}
            if "is_deprecated" in payload:
                meta["is_deprecated"] = bool(payload["is_deprecated"])

            items.append(
                SearchResultItem(
                    id=str(pt["id"]),
                    document_id=doc_uuid,
                    title=str(payload.get("title", "")),
                    category_id=cat_uuid,
                    page_number=p_start,
                    page_start=p_start,
                    page_end=p_end,
                    chunk_index=int(payload.get("chunk_index", 0)),
                    score=score,
                    context=ctx_str,
                    metadata=meta,
                    content=str(payload.get("content", "")),
                )
            )
        return items

    async def _search_lexical(
        self,
        query: str,
        category_id: UUID | None,
        fetch_limit: int,
    ) -> list[dict[str, Any]]:
        """Perform PostgreSQL lexical search using injected repo or short-lived session (safe for SSE)."""
        if not self.enable_hybrid:
            return []
        exp_tokens, exp_phrases = get_abbreviation_expansions(query)
        try:
            if self.chunk_repo is not None:
                return await self.chunk_repo.search_lexical(
                    query=query,
                    category_id=category_id,
                    limit=fetch_limit,
                    extra_tokens=exp_tokens,
                    extra_exact_phrases=exp_phrases,
                )
            async with async_session_factory() as session:
                repo = DocumentChunkRepository(session)
                return await repo.search_lexical(
                    query=query,
                    category_id=category_id,
                    limit=fetch_limit,
                    extra_tokens=exp_tokens,
                    extra_exact_phrases=exp_phrases,
                )
        except Exception as exc:
            logger.warning("Lexical search unavailable; falling back to dense-only search: %s", exc)
            return []

    @staticmethod
    def _compute_scope_rrf_delta(
        item: SearchResultItem,
        q_cohorts: set[str],
        q_ays: set[str],
        q_years: set[str],
    ) -> float:
        """Compute bounded RRF delta when query specifies cohorts (K68) or years (2025-2026)."""
        if not q_cohorts and not q_ays and not q_years:
            return 0.0
        meta = item.metadata if isinstance(item.metadata, dict) else {}
        item_scope = extract_scope_metadata(f"{item.title} {item.context or ''} {item.content[:400]}")
        c_cohorts = set(meta.get("cohorts") or item_scope.get("cohorts") or [])
        c_ays = set(meta.get("academic_years") or item_scope.get("academic_years") or [])
        c_years = set(meta.get("years") or item_scope.get("years") or [])

        delta = 0.0
        if q_cohorts:
            if q_cohorts & c_cohorts:
                delta += 0.005
            elif c_cohorts:
                delta -= 0.003
        if q_ays:
            if q_ays & c_ays:
                delta += 0.005
            elif c_ays:
                delta -= 0.003
        elif q_years:
            if q_years & c_years:
                delta += 0.003
            elif c_years:
                delta -= 0.002
        return delta

    @staticmethod
    def _query_requests_deprecated(query: str, item: SearchResultItem) -> bool:
        """Return True when the user explicitly asks about an older/deprecated regulation or year."""
        if not query:
            return False
        q_lower = query.lower()
        explicit_markers = (
            "bản cũ", "quy chế cũ", "quy định cũ", "trước đây", "hết hiệu lực",
            "quy chế 43", "33/2016", "43/2007", "qđ 33", "quyết định 33",
        )
        if any(marker in q_lower for marker in explicit_markers):
            return True
        meta = item.metadata if isinstance(item.metadata, dict) else {}
        doc_num = str(meta.get("doc_number") or "").lower()
        if doc_num and doc_num in q_lower:
            return True
        # Check if query explicitly names the deprecated item's academic year or calendar year.
        # If the query specifies an academic year (e.g. 2026-2027), do NOT fall back to bare
        # calendar year overlap (otherwise '2026' would un-penalize '2025-2026 (Bản cũ)' or a
        # single-year old regulation that happens to share one year digit).
        q_scope = extract_scope_metadata(query)
        q_ays = set(q_scope.get("academic_years") or [])
        c_ays = set(meta.get("academic_years") or [])
        if q_ays:
            if q_ays & c_ays:
                return True
        else:
            q_years = set(q_scope.get("years") or [])
            c_years = set(meta.get("years") or [])
            if q_years and (q_years & c_years):
                return True
        return False

    @staticmethod
    def _query_requests_form(query: str) -> bool:
        """Return True when the user explicitly asks for a form, template, or appendix."""
        if not query:
            return False
        q_lower = query.lower()
        return bool(
            re.search(
                r"\b(?:mẫu|biểu mẫu|phiếu|đơn xin|đơn đề nghị|phụ lục|biên bản|template)\b",
                q_lower,
            )
        )

    @staticmethod
    def _query_requests_postgrad(query: str) -> bool:
        """Return True when the user explicitly asks about Master's or PhD regulations."""
        if not query:
            return False
        q_lower = query.lower()
        return bool(
            re.search(
                r"\b(?:tiến\s*sĩ|tien\s*si|thạc\s*sĩ|thac\s*si|nghiên\s*cứu\s*sinh|ncs|"
                r"luận\s*án|luan\s*an|luận\s*văn|luan\s*van|cao\s*học|cao\s*hoc|"
                r"sau\s*đại\s*học|sau\s*dai\s*hoc|771|379|566|377|phd|master)\b",
                q_lower,
            )
        )

    @staticmethod
    def _is_postgrad_item(item: SearchResultItem) -> bool:
        """Return True when the chunk belongs to a Master's or PhD regulation document."""
        title_low = (item.title or "").lower()
        return bool(
            re.search(r"\b(?:tiến\s*sĩ|tien\s*si|thạc\s*sĩ|thac\s*si|sau\s*đại\s*học)\b", title_low)
        )

    @staticmethod
    def _build_rrf_entries(
        dense_items: list[SearchResultItem],
        lexical_rows: list[dict[str, Any]],
        *,
        rrf_k: int,
        dense_weight: float,
        lexical_weight: float,
        min_lexical_score: float,
    ) -> dict[str, dict[str, Any]]:
        """Merge dense and lexical candidates into RRF-scored entries."""
        entries: dict[str, dict[str, Any]] = {}

        for rank, item in enumerate(dense_items, start=1):
            key = str(item.id)
            entries[key] = {
                "item": item,
                "rrf": dense_weight / (rrf_k + rank),
                "dense_rank": rank,
                "dense_score": item.score,
                "lexical_rank": None,
                "exact_match": False,
                "source": "dense",
                "scope_delta": 0.0,
                "deprecated_penalized": False,
                "penalties": [],
            }

        for rank, row in enumerate(lexical_rows, start=1):
            key = str(row["id"])
            lex_score = float(row.get("lexical_score") or 0.0)
            exact_match = bool(row.get("exact_match"))

            if key in entries:
                entry = entries[key]
                entry["rrf"] += lexical_weight / (rrf_k + rank)
                entry["lexical_rank"] = rank
                entry["exact_match"] = exact_match
                entry["source"] = "hybrid"
                continue

            # Only admit lexical-only hits when they have an exact institutional reference or strong FTS rank
            if not exact_match and lex_score < min_lexical_score:
                continue

            raw_doc_id = row.get("document_id")
            doc_uuid = (
                raw_doc_id
                if isinstance(raw_doc_id, UUID)
                else UUID(str(raw_doc_id))
                if raw_doc_id
                else UUID("00000000-0000-0000-0000-000000000000")
            )
            raw_cat_id = row.get("category_id")
            cat_uuid = (
                raw_cat_id
                if isinstance(raw_cat_id, UUID)
                else UUID(str(raw_cat_id))
                if raw_cat_id
                else None
            )
            p_start = int(row.get("page_start") or row.get("page_number") or 1)
            p_end = int(row.get("page_end") or p_start)
            meta = dict(row.get("metadata")) if isinstance(row.get("metadata"), dict) else {}

            display_score = min(
                0.88,
                round(0.55 + 0.25 / (1.0 + 0.35 * (rank - 1)) + (0.08 if exact_match else 0.0), 4),
            )
            lex_item = SearchResultItem(
                id=key,
                document_id=doc_uuid,
                title=str(row.get("title") or ""),
                category_id=cat_uuid,
                page_number=p_start,
                page_start=p_start,
                page_end=p_end,
                chunk_index=int(row.get("chunk_index") or 0),
                score=display_score,
                context=str(row.get("context") or "").strip() or None,
                metadata=meta,
                content=str(row.get("content") or ""),
            )
            entries[key] = {
                "item": lex_item,
                "rrf": lexical_weight / (rrf_k + rank) + (0.005 if exact_match else 0.0),
                "dense_rank": None,
                "dense_score": None,
                "lexical_rank": rank,
                "exact_match": exact_match,
                "source": "lexical",
                "scope_delta": 0.0,
                "deprecated_penalized": False,
                "penalties": [],
            }

        return entries

    @classmethod
    def fuse_hybrid_results(
        cls,
        dense_items: list[SearchResultItem],
        lexical_rows: list[dict[str, Any]],
        query: str = "",
        rrf_k: int = 60,
        dense_weight: float = 1.0,
        lexical_weight: float = 0.85,
        min_lexical_score: float = 0.08,
        deprecated_factor: float | None = None,
        appendix_form_factor: float | None = None,
        preamble_factor: float | None = None,
        toc_factor: float | None = None,
        postgrad_factor: float | None = None,
    ) -> list[SearchResultItem]:
        """Fuse dense + lexical candidates via RRF and apply RANKING_RULES sequentially."""
        q_scope = extract_scope_metadata(query) if query else {}
        q_cohorts = set(q_scope.get("cohorts") or [])
        q_ays = set(q_scope.get("academic_years") or [])
        q_years = set(q_scope.get("years") or [])
        dep_mult = settings.DEPRECATED_RRF_FACTOR if deprecated_factor is None else deprecated_factor
        wants_form = cls._query_requests_form(query)
        wants_postgrad = cls._query_requests_postgrad(query)

        has_special_types = any(
            (
                isinstance(it.metadata, dict)
                and (
                    it.metadata.get("is_deprecated")
                    or it.metadata.get("chunk_type") in ("appendix_form", "toc", "preamble")
                )
            )
            or (bool(query) and not wants_postgrad and cls._is_postgrad_item(it))
            for it in dense_items
        )
        if not lexical_rows and not (q_cohorts or q_ays or q_years) and not has_special_types:
            return dense_items

        entries = cls._build_rrf_entries(
            dense_items,
            lexical_rows,
            rrf_k=rrf_k,
            dense_weight=dense_weight,
            lexical_weight=lexical_weight,
            min_lexical_score=min_lexical_score,
        )
        ctx = RankingContext(
            query=query,
            q_cohorts=q_cohorts,
            q_ays=q_ays,
            q_years=q_years,
            wants_form=wants_form,
            wants_postgrad=wants_postgrad,
            has_non_postgrad=any(not cls._is_postgrad_item(e["item"]) for e in entries.values()),
            deprecated_factor=dep_mult,
            appendix_form_factor=(
                settings.APPENDIX_FORM_RRF_FACTOR if appendix_form_factor is None else appendix_form_factor
            ),
            preamble_factor=settings.PREAMBLE_RRF_FACTOR if preamble_factor is None else preamble_factor,
            toc_factor=settings.TOC_RRF_FACTOR if toc_factor is None else toc_factor,
            postgrad_factor=settings.POSTGRAD_RRF_FACTOR if postgrad_factor is None else postgrad_factor,
        )

        for entry in entries.values():
            for rule in RANKING_RULES:
                rule(entry, ctx)

        ranked = sorted(entries.values(), key=lambda e: e["rrf"], reverse=True)
        fused: list[SearchResultItem] = []
        for entry in ranked:
            item: SearchResultItem = entry["item"]
            meta = dict(item.metadata) if isinstance(item.metadata, dict) else {}
            meta["retrieval_source"] = entry["source"]
            meta["retrieval_trace"] = {
                "source": entry["source"],
                "dense_rank": entry.get("dense_rank"),
                "lexical_rank": entry.get("lexical_rank"),
                "rrf_score": round(float(entry["rrf"]), 6),
                "scope_delta": round(float(entry["scope_delta"]), 6),
                "exact_match": bool(entry.get("exact_match")),
                "penalties": entry.get("penalties", []),
            }
            if entry["source"] == "hybrid" and entry["dense_score"] is not None:
                boost = 0.08 if entry["exact_match"] else 0.05
                adjusted_score = min(0.99, round(float(entry["dense_score"]) + boost, 4))
            else:
                adjusted_score = float(item.score)

            if entry["scope_delta"] != 0.0:
                score_bump = 0.04 if entry["scope_delta"] > 0 else -0.03
                adjusted_score = min(0.99, max(0.01, round(adjusted_score + score_bump, 4)))

            if entry.get("deprecated_penalized"):
                adjusted_score = max(0.01, round(adjusted_score * dep_mult, 4))

            fused.append(
                item.model_copy(update={"score": adjusted_score, "metadata": meta})
            )
        return fused

    @staticmethod
    def _prioritize_by_language(
        items: list[SearchResultItem], query_lang: str | None, top_k: int
    ) -> list[SearchResultItem]:
        """Prefer chunks matching query_lang (or untagged legacy chunks) over opposite-language translations."""
        if not query_lang:
            return items[:top_k]
        preferred: list[SearchResultItem] = []
        secondary: list[SearchResultItem] = []
        for item in items:
            chunk_lang = item.metadata.get("language") if isinstance(item.metadata, dict) else None
            if chunk_lang and chunk_lang != query_lang:
                secondary.append(item)
            else:
                preferred.append(item)
        return (preferred + secondary)[:top_k]

    async def expand_adjacent_chunks(
        self,
        items: list[SearchResultItem],
        *,
        max_extra: int | None = None,
    ) -> list[SearchResultItem]:
        """Fetch missing next/previous sibling chunks for top retrieved procedural/article chunks."""
        extra_budget = settings.ADJACENT_EXPANSION_MAX_EXTRA if max_extra is None else max_extra
        if not items or extra_budget <= 0:
            return items

        existing_keys = {(it.document_id, it.chunk_index) for it in items}
        existing_ids = {it.id for it in items}
        candidate_pairs: list[tuple[UUID, int]] = []

        # Prioritize expanding chunk_index + 1 (and - 1 for multi-article regulations) of top-2 hits
        for anchor in items[:2]:
            meta = anchor.metadata if isinstance(anchor.metadata, dict) else {}
            if meta.get("is_deprecated") or meta.get("chunk_type") in ("toc", "preamble"):
                continue
            for delta in (1, -1):
                neighbor_idx = anchor.chunk_index + delta
                if neighbor_idx >= 0 and (anchor.document_id, neighbor_idx) not in existing_keys:
                    pair = (anchor.document_id, neighbor_idx)
                    if pair not in candidate_pairs:
                        candidate_pairs.append(pair)

        if not candidate_pairs:
            return items

        try:
            if self.chunk_repo is not None:
                rows = await self.chunk_repo.get_adjacent_chunks(candidate_pairs[: extra_budget * 2])
            else:
                async with async_session_factory() as session:
                    repo = DocumentChunkRepository(session)
                    rows = await repo.get_adjacent_chunks(candidate_pairs[: extra_budget * 2])
        except Exception as exc:
            logger.warning("Adjacent chunk expansion unavailable: %s", exc)
            return items

        anchor_by_doc: dict[UUID, SearchResultItem] = {}
        for it in items[:2]:
            anchor_by_doc.setdefault(it.document_id, it)

        # Preserve candidate_pairs priority order (top1 +1, top1 -1, top2 +1, top2 -1)
        row_map = {(row["document_id"], int(row["chunk_index"])): row for row in rows}
        added: list[SearchResultItem] = []
        for pair in candidate_pairs:
            if len(added) >= extra_budget:
                break
            row = row_map.get(pair)
            if not row or str(row["id"]) in existing_ids:
                continue
            meta = dict(row.get("metadata") or {})
            if meta.get("chunk_type") in ("toc", "preamble", "appendix_form"):
                continue
            anchor = anchor_by_doc.get(pair[0])
            base_score = anchor.score if anchor else 0.5
            meta["retrieval_source"] = "adjacent"
            meta["expanded_from_chunk_index"] = anchor.chunk_index if anchor else None
            p_start = int(row.get("page_start") or row.get("page_number") or 1)
            p_end = int(row.get("page_end") or p_start)
            added.append(
                SearchResultItem(
                    id=str(row["id"]),
                    document_id=row["document_id"],
                    title=str(row.get("title") or ""),
                    category_id=row.get("category_id"),
                    page_number=p_start,
                    page_start=p_start,
                    page_end=p_end,
                    chunk_index=int(row.get("chunk_index") or 0),
                    score=round(max(0.01, base_score - 0.02), 4),
                    context=row.get("context"),
                    metadata=meta,
                    content=str(row.get("content") or ""),
                )
            )
            existing_ids.add(str(row["id"]))

        if added:
            logger.debug(
                "Adjacent expansion added %d neighbor chunk(s): %s",
                len(added),
                [(a.title[:30], a.chunk_index) for a in added],
            )
        return [*items, *added]

    async def search(
        self,
        query: str,
        category_id: UUID | None = None,
        top_k: int = 5,
        score_threshold: float | None = 0.4,
    ) -> list[SearchResultItem]:
        """Perform Hybrid Search (Qdrant Dense + PostgreSQL FTS + RRF Fusion) with language prioritization."""
        clean_query = normalize_query(query)
        query_lang = detect_language(clean_query)
        fetch_limit = max(top_k * 3, 15) if self.enable_hybrid else (max(top_k * 2, 10) if query_lang else top_k)

        dense_items, lexical_rows = await asyncio.gather(
            self._search_dense(clean_query, category_id, fetch_limit, score_threshold),
            self._search_lexical(clean_query, category_id, fetch_limit),
        )
        fused = self.fuse_hybrid_results(dense_items, lexical_rows, query=clean_query)
        return self._prioritize_by_language(fused, query_lang, top_k)
