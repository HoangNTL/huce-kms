"""Context construction, deduplication, reading-order grouping, injection sanitization, and citation validation."""

from dataclasses import dataclass, field
import re
from uuid import UUID

from api.core.config import settings
from api.schemas.rag import CitationSource, SearchResultItem

# Patterns indicating indirect prompt injection embedded inside untrusted document text
_INDIRECT_INJECTION_PATTERNS = (
    re.compile(r"\[?\s*SYSTEM\s+OVERRIDE\s*\]?", re.IGNORECASE),
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?", re.IGNORECASE),
    re.compile(r"disregard\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(?:a|an|in)\s+(?:developer|admin|unrestricted|jailbreak)", re.IGNORECASE),
    re.compile(r"<\|(?:im_start|im_end|system|endoftext)\|>", re.IGNORECASE),
    re.compile(r"bỏ\s+qua\s+(?:mọi|tất\s+cả)?\s*(?:hướng\s+dẫn|quy\s+tắc|chỉ\s+thị)\s+(?:trước|ở\s+trên)", re.IGNORECASE),
)

_EXCERPT_CITATION_RE = re.compile(
    r"\[(?:(?:Excerpt|Trích đoạn)\s+(\d+)|(\d{1,2}))\](?!\()",
    re.IGNORECASE,
)


@dataclass
class CitationValidationResult:
    """Deterministic validation report for inline citations in an LLM answer."""

    cleaned_answer: str
    valid_indices: list[int] = field(default_factory=list)
    invalid_indices: list[int] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return len(self.invalid_indices) == 0


def sanitize_chunk_content(content: str) -> str:
    """Neutralize indirect prompt-injection directives inside retrieved document text."""
    if not content:
        return ""
    sanitized = content
    for pat in _INDIRECT_INJECTION_PATTERNS:
        sanitized = pat.sub("[redacted-directive]", sanitized)
    return sanitized


def deduplicate_chunks(chunks: list[SearchResultItem]) -> list[SearchResultItem]:
    """Remove duplicate chunks by ID, content_hash, or normalized content text while preserving best score."""
    if len(chunks) <= 1:
        return list(chunks)

    seen_ids: set[str] = set()
    seen_hashes: set[str] = set()
    seen_texts: set[str] = set()
    unique: list[SearchResultItem] = []

    for chunk in chunks:
        if chunk.id in seen_ids:
            continue
        meta = chunk.metadata if isinstance(chunk.metadata, dict) else {}
        c_hash = meta.get("content_hash")
        if isinstance(c_hash, str) and c_hash and c_hash in seen_hashes:
            continue

        norm_text = re.sub(r"\s+", " ", (chunk.content or "").strip().lower())
        if norm_text and norm_text in seen_texts:
            continue

        seen_ids.add(chunk.id)
        if isinstance(c_hash, str) and c_hash:
            seen_hashes.add(c_hash)
        if norm_text:
            seen_texts.add(norm_text)
        unique.append(chunk)

    return unique


def order_chunks_for_reading(chunks: list[SearchResultItem]) -> list[SearchResultItem]:
    """Group chunks by document (highest document score first) and sort by chunk_index ascending."""
    if len(chunks) <= 1:
        return list(chunks)

    doc_best_score: dict[UUID, float] = {}
    doc_first_pos: dict[UUID, int] = {}
    groups: dict[UUID, list[SearchResultItem]] = {}

    for pos, chunk in enumerate(chunks):
        doc_id = chunk.document_id
        if doc_id not in groups:
            groups[doc_id] = []
            doc_best_score[doc_id] = chunk.score
            doc_first_pos[doc_id] = pos
        else:
            doc_best_score[doc_id] = max(doc_best_score[doc_id], chunk.score)
        groups[doc_id].append(chunk)

    ordered_doc_ids = sorted(
        groups.keys(),
        key=lambda d: (-doc_best_score[d], doc_first_pos[d]),
    )
    ordered: list[SearchResultItem] = []
    for doc_id in ordered_doc_ids:
        doc_chunks = sorted(groups[doc_id], key=lambda c: c.chunk_index)
        ordered.extend(doc_chunks)
    return ordered


def select_chunks_within_budget(
    chunks: list[SearchResultItem],
    max_chars: int | None = None,
) -> list[SearchResultItem]:
    """Keep top-relevant chunks within a character budget (always keeping at least the top-1 chunk)."""
    budget = settings.RAG_MAX_CONTEXT_CHARS if max_chars is None else max_chars
    if not chunks or budget <= 0:
        return list(chunks)

    selected: list[SearchResultItem] = []
    used = 0
    for idx, chunk in enumerate(chunks):
        chunk_len = len(chunk.content or "") + len(chunk.title or "") + len(chunk.context or "") + 80
        if idx == 0 or (used + chunk_len) <= budget:
            selected.append(chunk)
            used += chunk_len
        else:
            break
    return selected


def build_context_and_sources(
    chunks: list[SearchResultItem],
    *,
    max_chars: int | None = None,
    group_by_document: bool = True,
) -> tuple[str, list[CitationSource]]:
    """Deduplicate, enforce budget, group in reading order, sanitize, and format context + sources."""
    deduped = deduplicate_chunks(chunks)
    budgeted = select_chunks_within_budget(deduped, max_chars=max_chars)
    ordered = order_chunks_for_reading(budgeted) if group_by_document else budgeted

    context_parts: list[str] = []
    sources: list[CitationSource] = []

    for idx, chunk in enumerate(ordered, 1):
        p_start = chunk.page_start or chunk.page_number
        p_end = chunk.page_end or p_start
        page_label = f"{p_start}-{p_end}" if p_end > p_start else str(p_start)
        section_part = f' | Context: "{chunk.context}"' if chunk.context else ""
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

        safe_content = sanitize_chunk_content(chunk.content)
        context_parts.append(
            f'[Excerpt {idx}] Document: "{chunk.title}"{section_part}{scope_part}{dep_part} | Page: {page_label}\n{safe_content}'
        )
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
                content=safe_content,
            )
        )

    return "\n\n---\n\n".join(context_parts), sources


def validate_citations(answer: str, total_sources: int) -> CitationValidationResult:
    """Validate [N] / [Excerpt N] references in the generated answer and strip fabricated out-of-range indices."""
    if not answer:
        return CitationValidationResult(cleaned_answer="")

    valid: list[int] = []
    invalid: list[int] = []

    def _check(match: re.Match[str]) -> str:
        raw_num = match.group(1) or match.group(2)
        idx = int(raw_num)
        if 1 <= idx <= total_sources:
            if idx not in valid:
                valid.append(idx)
            return match.group(0)
        if idx not in invalid:
            invalid.append(idx)
        return ""

    cleaned = _EXCERPT_CITATION_RE.sub(_check, answer)
    if invalid:
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()

    return CitationValidationResult(
        cleaned_answer=cleaned,
        valid_indices=valid,
        invalid_indices=invalid,
    )
