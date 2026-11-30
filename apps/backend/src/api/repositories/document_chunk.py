from collections.abc import Sequence
import re
from typing import Any
from uuid import UUID

from sqlalchemy import and_, case, delete, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.constants.enums import DocumentStatus
from api.models.document import Document
from api.models.document_chunk import DocumentChunk
from api.repositories.base import BaseRepository

_TOKEN_RE = re.compile(r"[a-z0-9à-ỹ]+")
_DOC_CODE_RE = re.compile(r"\b\d{1,5}/[a-z0-9à-ỹ\-]{2,20}\b", re.IGNORECASE)
_DECISION_NO_RE = re.compile(
    r"\b(qđ|qd|quyết\s+định|quyet\s+dinh|thông\s+tư|thong\s+tu|nghị\s+định|nghi\s+dinh)\s*(?:số\s*|so\s*)?(\d{1,5})\b",
    re.IGNORECASE,
)
_ARTICLE_REF_RE = re.compile(r"\b(điều\s+\d+|khoản\s+\d+|chương\s+[ivxlcdm\d]+)\b", re.IGNORECASE)
_COURSE_CODE_RE = re.compile(r"\b[a-z]{2,4}\d{2,5}\b", re.IGNORECASE)

_LEXICAL_STOPWORDS = frozenset({
    "là", "gì", "như", "thế", "nào", "có", "không", "của", "và", "các", "những",
    "trong", "về", "cho", "với", "được", "theo", "tại", "bao", "nhiêu", "khi",
    "để", "từ", "hay", "hoặc", "bị", "một", "này", "kia", "đó", "nếu", "thì",
    "sao", "vì", "do", "bởi", "mà", "nhưng", "tôi", "em", "mình", "bạn", "hỏi",
    "xin", "biết", "nhé", "ạ", "ơi", "vậy", "đến", "trên", "dưới", "cần",
    "bn", "ak", "ạk", "ko", "dc", "đc", "vs", "voi", "nha", "nhỉ", "la", "can",
    "the", "is", "are", "was", "were", "what", "how", "when", "where", "who",
    "of", "in", "for", "to", "and", "or", "a", "an", "on", "at", "by", "with",
})


def extract_lexical_terms(query: str) -> tuple[list[str], list[str]]:
    """Extract normalized FTS tokens and exact institutional reference phrases from a query."""
    lowered = query.lower().strip()
    if not lowered:
        return [], []

    exact_phrases: list[str] = []
    for m in _DOC_CODE_RE.finditer(lowered):
        phrase = m.group(0).strip()
        if phrase not in exact_phrases:
            exact_phrases.append(phrase)
    for m in _DECISION_NO_RE.finditer(lowered):
        kind = " ".join(m.group(1).split())
        num = m.group(2).strip()
        if not num:
            continue
        candidates = [num] if len(num) >= 3 else [f"{num}/", f"{kind} {num}"]
        for cand in candidates:
            if cand not in exact_phrases:
                exact_phrases.append(cand)
    for m in _ARTICLE_REF_RE.finditer(lowered):
        phrase = " ".join(m.group(1).split())
        if phrase not in exact_phrases:
            exact_phrases.append(phrase)
    for m in _COURSE_CODE_RE.finditer(lowered):
        code = m.group(0).strip()
        if code not in exact_phrases:
            exact_phrases.append(code)

    tokens: list[str] = []
    seen: set[str] = set()
    for raw in _TOKEN_RE.findall(lowered):
        if raw in seen:
            continue
        if len(raw) == 1 and not raw.isdigit():
            continue
        if raw in _LEXICAL_STOPWORDS:
            continue
        seen.add(raw)
        tokens.append(raw)
        if len(tokens) >= 16:
            break

    return tokens, exact_phrases[:6]


def build_tsquery(tokens: list[str], operator: str = "|") -> str:
    """Build a safe PostgreSQL tsquery string ('|' or '&') from pre-sanitized alphanumeric tokens."""
    safe = [t for t in tokens if _TOKEN_RE.fullmatch(t)]
    sep = " & " if operator == "&" else " | "
    return sep.join(safe)


class DocumentChunkRepository(BaseRepository[DocumentChunk]):
    """Repository handling database operations for DocumentChunk entity."""

    def __init__(self, session: AsyncSession):
        super().__init__(DocumentChunk, session)

    async def create_bulk(self, chunks: list[DocumentChunk]) -> list[DocumentChunk]:
        """Persist multiple document chunks in a single flush operation."""
        self.session.add_all(chunks)
        await self.session.flush()
        return chunks

    async def get_by_document_id(self, document_id: UUID) -> Sequence[DocumentChunk]:
        """Fetch all chunks for a given document ordered by chunk_index."""
        stmt = (
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index.asc())
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def delete_by_document_id(self, document_id: UUID) -> int:
        """Delete all chunks belonging to a document."""
        stmt = delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
        result = await self.session.execute(stmt)
        await self.session.flush()
        return result.rowcount or 0

    async def get_adjacent_chunks(
        self, pairs: Sequence[tuple[UUID, int]]
    ) -> list[dict[str, Any]]:
        """Fetch specific (document_id, chunk_index) neighbor chunks from active indexed documents."""
        unique_pairs = list(dict.fromkeys((doc_id, idx) for doc_id, idx in pairs if idx >= 0))
        if not unique_pairs:
            return []

        conditions = [
            and_(DocumentChunk.document_id == doc_id, DocumentChunk.chunk_index == idx)
            for doc_id, idx in unique_pairs
        ]
        stmt = (
            select(
                DocumentChunk.id,
                DocumentChunk.document_id,
                Document.title,
                Document.category_id,
                Document.is_deprecated,
                DocumentChunk.page_number,
                DocumentChunk.page_start,
                DocumentChunk.page_end,
                DocumentChunk.chunk_index,
                DocumentChunk.context,
                DocumentChunk.chunk_metadata,
                DocumentChunk.content,
            )
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                Document.deleted_at.is_(None),
                Document.status == DocumentStatus.INDEXED,
                or_(*conditions),
            )
            .order_by(DocumentChunk.document_id.asc(), DocumentChunk.chunk_index.asc())
        )
        result = await self.session.execute(stmt)
        rows = result.mappings().all()

        return [
            {
                "id": str(row["id"]),
                "document_id": row["document_id"],
                "title": str(row["title"] or ""),
                "category_id": row["category_id"],
                "page_number": int(row["page_number"] or 1),
                "page_start": int(row["page_start"] or row["page_number"] or 1),
                "page_end": int(row["page_end"] or row["page_start"] or row["page_number"] or 1),
                "chunk_index": int(row["chunk_index"] or 0),
                "context": str(row["context"] or "").strip() or None,
                "metadata": {
                    **(dict(row["chunk_metadata"]) if isinstance(row["chunk_metadata"], dict) else {}),
                    "is_deprecated": bool(row["is_deprecated"]),
                },
                "content": str(row["content"] or ""),
            }
            for row in rows
        ]

    async def _query_fts(
        self,
        tsquery_str: str,
        exact_phrases: list[str],
        category_id: UUID | None,
        limit: int,
        exclude_ids: set[UUID] | None = None,
    ) -> list[dict[str, Any]]:
        """Execute a single GIN-indexed PostgreSQL FTS query against document_chunks."""
        chunk_text = func.coalesce(DocumentChunk.context, "") + literal(" ") + DocumentChunk.content
        combined_text = func.coalesce(Document.title, "") + literal(" ") + chunk_text
        # Expression matches ix_document_chunks_fts_simple GIN index exactly
        chunk_tsv = func.to_tsvector("simple", chunk_text)
        tsq = func.to_tsquery("simple", tsquery_str)
        fts_rank = func.ts_rank_cd(chunk_tsv, tsq)

        exact_bonus = literal(0.0)
        for phrase in exact_phrases:
            escaped = phrase.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            exact_bonus = exact_bonus + case(
                (combined_text.ilike(f"%{escaped}%", escape="\\"), 0.5),
                else_=0.0,
            )

        total_score = (fts_rank + exact_bonus).label("lexical_score")
        exact_hit = (exact_bonus > 0).label("exact_match")

        stmt = (
            select(
                DocumentChunk.id,
                DocumentChunk.document_id,
                Document.title,
                Document.category_id,
                Document.is_deprecated,
                DocumentChunk.page_number,
                DocumentChunk.page_start,
                DocumentChunk.page_end,
                DocumentChunk.chunk_index,
                DocumentChunk.context,
                DocumentChunk.chunk_metadata,
                DocumentChunk.content,
                total_score,
                exact_hit,
            )
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                Document.deleted_at.is_(None),
                Document.status == DocumentStatus.INDEXED,
                chunk_tsv.op("@@")(tsq),
            )
        )

        if category_id is not None:
            stmt = stmt.where(Document.category_id == category_id)
        if exclude_ids:
            stmt = stmt.where(~DocumentChunk.id.in_(exclude_ids))

        stmt = stmt.order_by(total_score.desc(), DocumentChunk.chunk_index.asc()).limit(limit)
        result = await self.session.execute(stmt)
        rows = result.mappings().all()

        return [
            {
                "id": str(row["id"]),
                "uuid": row["id"],
                "document_id": row["document_id"],
                "title": str(row["title"] or ""),
                "category_id": row["category_id"],
                "page_number": int(row["page_number"] or 1),
                "page_start": int(row["page_start"] or row["page_number"] or 1),
                "page_end": int(row["page_end"] or row["page_start"] or row["page_number"] or 1),
                "chunk_index": int(row["chunk_index"] or 0),
                "context": str(row["context"] or "").strip() or None,
                "metadata": {
                    **(dict(row["chunk_metadata"]) if isinstance(row["chunk_metadata"], dict) else {}),
                    "is_deprecated": bool(row["is_deprecated"]),
                },
                "content": str(row["content"] or ""),
                "lexical_score": float(row["lexical_score"] or 0.0),
                "exact_match": bool(row["exact_match"]),
            }
            for row in rows
        ]

    async def search_lexical(
        self,
        query: str,
        category_id: UUID | None = None,
        limit: int = 20,
        extra_tokens: Sequence[str] | None = None,
        extra_exact_phrases: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Perform GIN-indexed PostgreSQL Full-Text Search (strict AND first, OR + optional expansion fallback)."""
        tokens, exact_phrases = extract_lexical_terms(query)
        if not tokens:
            return []

        merged_exact = list(dict.fromkeys([*exact_phrases, *(extra_exact_phrases or ())]))[:8]

        results: list[dict[str, Any]] = []
        if len(tokens) >= 2:
            and_tsq = build_tsquery(tokens, operator="&")
            if and_tsq:
                results = await self._query_fts(and_tsq, merged_exact, category_id, limit)

        if len(results) < limit:
            or_tokens = list(dict.fromkeys([*tokens, *(extra_tokens or ())]))[:24]
            or_tsq = build_tsquery(or_tokens, operator="|")
            if or_tsq and (len(or_tokens) == 1 or len(results) < limit):
                seen_uuids = {r["uuid"] for r in results}
                extra = await self._query_fts(
                    or_tsq,
                    merged_exact,
                    category_id,
                    limit - len(results),
                    exclude_ids=seen_uuids or None,
                )
                results.extend(extra)

        for r in results:
            r.pop("uuid", None)
        return results
