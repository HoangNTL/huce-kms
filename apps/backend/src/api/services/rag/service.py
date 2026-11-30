import asyncio
import json
import logging
import re
from collections.abc import AsyncGenerator
from typing import Any
from uuid import UUID
from google import genai

from api.core.config import settings
from api.core.database import async_session_factory
from api.core.exceptions import BadRequestException
from api.repositories.document_chunk import DocumentChunkRepository
from api.schemas.rag import (
    CitationSource,
    RAGQueryResponse,
    SearchResultItem,
)
from api.services.ai.managers.embedding_manager import EmbeddingManager
from api.services.ai.managers.generation_manager import GenerationManager
from api.services.ai.schemas.ai import (
    AIProviderError,
    GenerationRequest,
)
from api.services.rag.patterns import (
    detect_language,
    expand_abbreviations_for_embedding,
    extract_scope_metadata,
    get_abbreviation_expansions,
)
from api.services.rag.vector_store import QdrantVectorStore

logger = logging.getLogger("huce_kms.rag.service")

HUCE_SYSTEM_INSTRUCTION = """You are an intelligent, authoritative AI assistant for Hanoi University of Civil Engineering (HUCE - Trường Đại học Xây dựng Hà Nội).
Your role is to assist students, faculty, and staff by answering questions about university regulations, academic guidelines, graduation thesis processes, scholarships, tuition fees, and administrative procedures.

Strict Guidelines:
1. Base your answer strictly on the provided Context excerpts.
2. If the context does not contain enough information to answer the question accurately, state clearly and politely that the current university documents do not contain this information. Do not fabricate, hallucinate, or assume institutional policies.
3. Reference the relevant document titles and page numbers when explaining rules, criteria, or steps.
4. Respond in the same language as the user query (if the query is in Vietnamese, reply in natural, clear, professional Vietnamese; if in English, reply in English).
5. Format your answers clearly using markdown (bullet points, bold text for key terms).
6. Common HUCE abbreviations: QLĐT (Quản lý đào tạo), CTCT&QLSV (Công tác chính trị và Quản lý sinh viên), ĐATN (Đồ án tốt nghiệp), CTĐT (Chương trình đào tạo), CĐR (Chuẩn đầu ra), ĐTBTL (Điểm trung bình tích lũy), TC (tín chỉ), HP (học phần), ĐHXDHN/HUCE (Trường Đại học Xây dựng Hà Nội)."""


class RAGService:
    """Orchestrates semantic retrieval, prompt augmentation, and multi-provider generative QA."""

    def __init__(
        self,
        embedder: EmbeddingManager | None = None,
        vector_store: QdrantVectorStore | None = None,
        generation_manager: GenerationManager | None = None,
        llm_model: str = settings.LLM_MODEL,
        chunk_repo: DocumentChunkRepository | None = None,
        enable_hybrid: bool = True,
    ):
        self.embedder = embedder or EmbeddingManager()
        self.vector_store = vector_store or QdrantVectorStore()
        self.generation_manager = generation_manager or GenerationManager()
        self.llm_model = llm_model
        self.chunk_repo = chunk_repo
        self.enable_hybrid = enable_hybrid
        self._llm_client: genai.Client | None = None

    @property
    def llm_client(self) -> genai.Client:
        """Backwards-compatible access to Google GenAI client."""
        api_key = settings.GEMINI_API_KEY
        if not api_key:
            raise BadRequestException(
                message="GEMINI_API_KEY is not configured. Please provide GEMINI_API_KEY in .env file."
            )
        if self._llm_client is None:
            self._llm_client = genai.Client(api_key=api_key)
        return self._llm_client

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
    ) -> list[SearchResultItem]:
        """Fuse Qdrant dense results and PostgreSQL lexical matches using Reciprocal Rank Fusion (RRF)."""
        q_scope = extract_scope_metadata(query) if query else {}
        q_cohorts = set(q_scope.get("cohorts") or [])
        q_ays = set(q_scope.get("academic_years") or [])
        q_years = set(q_scope.get("years") or [])
        dep_mult = settings.DEPRECATED_RRF_FACTOR if deprecated_factor is None else deprecated_factor
        form_mult = settings.APPENDIX_FORM_RRF_FACTOR if appendix_form_factor is None else appendix_form_factor
        preamble_mult = settings.PREAMBLE_RRF_FACTOR if preamble_factor is None else preamble_factor
        toc_mult = settings.TOC_RRF_FACTOR if toc_factor is None else toc_factor
        wants_form = cls._query_requests_form(query)

        has_special_types = any(
            isinstance(it.metadata, dict)
            and (
                it.metadata.get("is_deprecated")
                or it.metadata.get("chunk_type") in ("appendix_form", "toc", "preamble")
            )
            for it in dense_items
        )
        if not lexical_rows and not (q_cohorts or q_ays or q_years) and not has_special_types:
            return dense_items

        entries: dict[str, dict[str, Any]] = {}

        for rank, item in enumerate(dense_items, start=1):
            key = str(item.id)
            entries[key] = {
                "item": item,
                "rrf": dense_weight / (rrf_k + rank),
                "dense_score": item.score,
                "lexical_rank": None,
                "exact_match": False,
                "source": "dense",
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
                "dense_score": None,
                "lexical_rank": rank,
                "exact_match": exact_match,
                "source": "lexical",
            }

        for entry in entries.values():
            item = entry["item"]
            scope_delta = cls._compute_scope_rrf_delta(item, q_cohorts, q_ays, q_years)
            entry["rrf"] += scope_delta
            entry["scope_delta"] = scope_delta

            meta = item.metadata if isinstance(item.metadata, dict) else {}
            is_dep = bool(meta.get("is_deprecated"))
            ctype = meta.get("chunk_type")

            entry["deprecated_penalized"] = False
            if is_dep and not cls._query_requests_deprecated(query, item):
                entry["rrf"] *= dep_mult
                entry["deprecated_penalized"] = True

            if ctype == "toc":
                entry["rrf"] *= toc_mult
            elif ctype == "appendix_form" and not wants_form:
                entry["rrf"] *= form_mult
            elif ctype == "preamble":
                entry["rrf"] *= preamble_mult

        ranked = sorted(entries.values(), key=lambda e: e["rrf"], reverse=True)
        fused: list[SearchResultItem] = []
        for entry in ranked:
            item: SearchResultItem = entry["item"]
            meta = dict(item.metadata) if isinstance(item.metadata, dict) else {}
            meta["retrieval_source"] = entry["source"]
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

    async def search(
        self,
        query: str,
        category_id: UUID | None = None,
        top_k: int = 5,
        score_threshold: float | None = 0.4,
    ) -> list[SearchResultItem]:
        """Perform Hybrid Search (Qdrant Dense + PostgreSQL FTS + RRF Fusion) with language prioritization."""
        query_lang = detect_language(query)
        fetch_limit = max(top_k * 3, 15) if self.enable_hybrid else (max(top_k * 2, 10) if query_lang else top_k)

        dense_items, lexical_rows = await asyncio.gather(
            self._search_dense(query, category_id, fetch_limit, score_threshold),
            self._search_lexical(query, category_id, fetch_limit),
        )
        fused = self.fuse_hybrid_results(dense_items, lexical_rows, query=query)
        return self._prioritize_by_language(fused, query_lang, top_k)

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

    def _build_context_and_sources(
        self, chunks: list[SearchResultItem]
    ) -> tuple[str, list[CitationSource]]:
        """Construct formatted context text and structured citation sources from search results."""
        context_parts: list[str] = []
        sources: list[CitationSource] = []

        for idx, chunk in enumerate(chunks, 1):
            p_start = chunk.page_start or chunk.page_number
            p_end = chunk.page_end or p_start
            page_label = f"{p_start}-{p_end}" if p_end > p_start else str(p_start)
            section_part = f" | Context: \"{chunk.context}\"" if chunk.context else ""
            meta = chunk.metadata if isinstance(chunk.metadata, dict) else {}
            scope_tokens: list[str] = []
            if cohorts := meta.get("cohorts"):
                scope_tokens.append(",".join(str(c) for c in cohorts[:4]))
            if ays := meta.get("academic_years"):
                scope_tokens.append(",".join(str(y) for y in ays[:2]))
            elif years := meta.get("years"):
                scope_tokens.append(",".join(str(y) for y in years[:2]))
            scope_part = f" | Scope: {' / '.join(scope_tokens)}" if scope_tokens else ""
            dep_part = " | Trạng thái: (đã hết hiệu lực)" if meta.get("is_deprecated") else ""
            context_parts.append(
                f"[Excerpt {idx}] Document: \"{chunk.title}\"{section_part}{scope_part}{dep_part} | Page: {page_label}\n{chunk.content}"
            )
            # Create snippet preview (first 200 chars)
            snippet = chunk.content[:200] + ("..." if len(chunk.content) > 200 else "")
            sources.append(
                CitationSource(
                    document_id=chunk.document_id,
                    title=chunk.title,
                    page_number=p_start,
                    page_start=p_start,
                    page_end=p_end,
                    chunk_index=chunk.chunk_index,
                    score=chunk.score,
                    context=chunk.context,
                    metadata=chunk.metadata,
                    snippet=snippet,
                )
            )

        context_str = "\n\n---\n\n".join(context_parts)
        return context_str, sources

    async def query(
        self,
        query: str,
        category_id: UUID | None = None,
        top_k: int = 5,
        temperature: float = 0.3,
    ) -> RAGQueryResponse:
        """Execute RAG question-answering with context retrieval and multi-provider LLM synthesis."""
        # 1. Retrieve relevant knowledge chunks
        chunks = await self.search(
            query=query,
            category_id=category_id,
            top_k=top_k,
            score_threshold=0.35,
        )

        # 2. Handle case where no relevant context is found in knowledge base
        if not chunks:
            fallback_message = (
                "Hiện tại hệ thống cơ sở tri thức chưa có tài liệu quy định liên quan đến câu hỏi của bạn. "
                "Vui lòng liên hệ Phòng Đào tạo hoặc Bộ phận Công tác sinh viên HUCE để được hướng dẫn chi tiết."
            )
            return RAGQueryResponse(
                query=query,
                answer=fallback_message,
                sources=[],
                total_sources=0,
            )

        # 3. Build augmented prompt
        context_str, sources = self._build_context_and_sources(chunks)
        augmented_prompt = f"User Question: {query}\n\nInstitutional Context Excerpts:\n{context_str}\n\nPlease provide a clear, accurate answer referencing the documents above."

        # 4. Generate answer via Multi-Provider GenerationManager with automatic fallback
        gen_request = GenerationRequest(
            prompt=augmented_prompt,
            system_instruction=HUCE_SYSTEM_INSTRUCTION,
            temperature=temperature,
        )

        try:
            result = await self.generation_manager.generate(gen_request)
            answer_text = result.text or "Unable to generate an answer from the provided context."

            return RAGQueryResponse(
                query=query,
                answer=answer_text,
                sources=sources,
                total_sources=len(sources),
            )
        except AIProviderError as pie:
            logger.error("Multi-provider generation failed: %s", pie)
            raise BadRequestException(
                message=f"Lỗi tạo câu trả lời từ AI ({pie.provider}): {pie.message}"
            ) from pie
        except Exception as e:
            logger.error("Unexpected error in RAG answer generation: %s", e)
            raise BadRequestException(
                message=f"Error generating answer via AI provider: {str(e)}"
            ) from e

    async def stream_query(
        self,
        query: str,
        category_id: UUID | None = None,
        top_k: int = 5,
        temperature: float = 0.3,
    ) -> AsyncGenerator[str, None]:
        """Execute RAG query yielding Server-Sent Events (SSE) tokens for real-time chat streaming."""
        # 1. Retrieve relevant knowledge chunks
        chunks = await self.search(
            query=query,
            category_id=category_id,
            top_k=top_k,
            score_threshold=0.35,
        )

        if not chunks:
            fallback_text = (
                "Hiện tại hệ thống cơ sở tri thức chưa có tài liệu quy định liên quan đến câu hỏi của bạn. "
                "Vui lòng liên hệ Phòng Đào tạo hoặc Bộ phận Công tác sinh viên HUCE để được hỗ trợ."
            )
            yield f"data: {json.dumps({'type': 'token', 'content': fallback_text}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'sources', 'sources': []}, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
            return

        context_str, sources = self._build_context_and_sources(chunks)
        augmented_prompt = f"User Question: {query}\n\nInstitutional Context Excerpts:\n{context_str}\n\nPlease provide a clear, accurate answer referencing the documents above."

        gen_request = GenerationRequest(
            prompt=augmented_prompt,
            system_instruction=HUCE_SYSTEM_INSTRUCTION,
            temperature=temperature,
        )

        try:
            async for token in self.generation_manager.generate_stream(gen_request):
                if token.content:
                    payload = {"type": "token", "content": token.content}
                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

            # Send citation sources at stream end
            sources_payload = {
                "type": "sources",
                "sources": [s.model_dump() for s in sources],
            }
            yield f"data: {json.dumps(sources_payload, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"

        except Exception as e:
            logger.error("Multi-provider streaming generation failed: %s", e)
            error_payload = {"type": "error", "message": f"Streaming failed: {str(e)}"}
            yield f"data: {json.dumps(error_payload, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
