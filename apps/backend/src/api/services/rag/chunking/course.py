"""Structure-aware chunker for HUCE course catalog / syllabus description documents."""

import re
from typing import Any

from api.core.config import settings
from api.services.rag.chunking.base import BaseChunker
from api.services.rag.chunking.recursive import RecursiveTextChunker

# Matches course headers like:
# "1. [420111], [Triết học Mác - Lê Nin], [3TC - 42 - 6 - 0]"
# Also tolerates flexible whitespace, missing commas, or unbracketed names.
COURSE_HEADER_RE = re.compile(
    r"^(?P<seq>\d+)\.\s*\[(?P<code>\d{6,7})\](?:\s*,?\s*\[(?P<name>[^\]]+)\])?(?:\s*,?\s*\[(?P<credits>[^\]]+)\])?(?P<tail>.*)$"
)
_TOC_TRAILING_PAGE_RE = re.compile(r"(?:\.{2,}|…)\s*\d{1,3}\s*$")
_STANDALONE_TOC_PAGE_RE = re.compile(r"^(?:\.{2,}|…)\s*\d{1,3}\s*$")


class CourseCatalogChunker(BaseChunker):
    """Chunker splitting course description catalogs cleanly by course entry `[Code] Name`."""

    def __init__(
        self,
        document_title: str | None = None,
        max_chunk_size: int = settings.CHUNK_SIZE,
        max_tokens: int = 600,
    ):
        self.document_title = document_title.strip() if document_title else None
        self.max_chunk_size = max(400, max_chunk_size)
        self.max_tokens = max(150, max_tokens)

    @classmethod
    def has_course_catalog_structure(cls, pages: list[dict[str, Any]]) -> bool:
        """Return True when pages contain at least 3 numbered `[6-7 digit code]` course entries."""
        codes: set[str] = set()
        for page in pages:
            text = str(page.get("cleaned_text") or page.get("text") or "")
            for line in text.split("\n"):
                m = COURSE_HEADER_RE.match(line.strip())
                if m:
                    codes.add(m.group("code"))
                    if len(codes) >= 3:
                        return True
        return False

    @staticmethod
    def _parse_course_header(
        lines: list[tuple[int, str]], idx: int
    ) -> tuple[re.Match[str] | None, str, int, bool]:
        """Parse a possibly wrapped course header line and detect whether it is a TOC entry.

        Returns:
            (match, combined_header_line, next_idx, is_toc_entry)
        """
        _, line = lines[idx]
        m = COURSE_HEADER_RE.match(line)
        if not m:
            return None, line, idx + 1, False

        combined = line
        next_idx = idx + 1

        # Handle wrapped header lines where closing ']' or '... page' lands on the next line
        if combined.count("[") > combined.count("]") and next_idx < len(lines):
            combined = f"{combined} {lines[next_idx][1]}".strip()
            next_idx += 1
            m = COURSE_HEADER_RE.match(combined) or m

        is_toc = bool(_TOC_TRAILING_PAGE_RE.search(combined))
        if not is_toc and next_idx < len(lines):
            peek = lines[next_idx][1]
            if _STANDALONE_TOC_PAGE_RE.match(peek):
                is_toc = True
                combined = f"{combined} {peek}".strip()
                next_idx += 1

        return m, combined, next_idx, is_toc

    @staticmethod
    def _split_sentences(text: str) -> list[str]:
        """Split a paragraph into clean sentences without breaking inside abbreviations or decimals."""
        parts = re.split(r"(?<=[.!?])\s+(?=[A-ZÀ-ỸĐ0-9\[])", text.strip())
        return [p.strip() for p in parts if p.strip()]

    def _split_long_course(
        self,
        course_label: str,
        body_blocks: list[tuple[int, int, str]],
    ) -> list[tuple[int, int, str]]:
        """Split a course exceeding max_chunk_size/max_tokens strictly at paragraph/sentence boundaries."""
        results: list[tuple[int, int, str]] = []
        buf_parts: list[str] = []
        buf_start = body_blocks[0][0]
        buf_end = body_blocks[0][1]

        def flush() -> None:
            if not buf_parts:
                return
            joined = "\n\n".join(buf_parts).strip()
            if results:
                # Continuation chunk: prefix course label so it never starts mid-context/lowercase
                joined = f"{course_label} (tiếp):\n{joined}"
            results.append((buf_start, buf_end, joined))
            buf_parts.clear()

        def fits(candidate: str) -> bool:
            prefix_overhead = len(course_label) + 12 if results else 0
            return (
                len(candidate) + prefix_overhead <= self.max_chunk_size
                and self.estimate_tokens(candidate) <= self.max_tokens - 15
            )

        for p_start, p_end, block in body_blocks:
            candidate = "\n\n".join([*buf_parts, block]) if buf_parts else block
            if fits(candidate):
                if not buf_parts:
                    buf_start, buf_end = p_start, p_end
                else:
                    buf_end = max(buf_end, p_end)
                buf_parts.append(block)
                continue

            if buf_parts:
                flush()

            if fits(block):
                buf_parts.append(block)
                buf_start, buf_end = p_start, p_end
                continue

            # Oversized single paragraph: split strictly on sentence boundaries
            sent_buf = ""
            for sent in self._split_sentences(block):
                cand_s = f"{sent_buf} {sent}".strip() if sent_buf else sent
                if fits(cand_s):
                    sent_buf = cand_s
                else:
                    if sent_buf:
                        buf_parts.append(sent_buf)
                        buf_start, buf_end = p_start, p_end
                        flush()
                    sent_buf = sent
            if sent_buf:
                buf_parts.append(sent_buf)
                buf_start, buf_end = p_start, p_end

        flush()
        return results

    def chunk_pages(self, pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Parse cover/TOC into a single `toc` chunk and each course description into clean `body` chunks."""
        flat_lines: list[tuple[int, str]] = []
        for page in pages:
            page_num = int(page.get("page_number", 1))
            raw = str(page.get("cleaned_text") or page.get("text") or "")
            for line in raw.split("\n"):
                stripped = line.strip()
                if stripped:
                    flat_lines.append((page_num, stripped))
                elif flat_lines and flat_lines[-1][1] != "":
                    flat_lines.append((page_num, ""))

        toc_lines: list[tuple[int, str]] = []
        courses: list[dict[str, Any]] = []
        current_course: dict[str, Any] | None = None
        seen_body_course = False

        idx = 0
        while idx < len(flat_lines):
            page_num, line = flat_lines[idx]
            if not line:
                if current_course is not None:
                    current_course["lines"].append((page_num, ""))
                idx += 1
                continue

            m, combined, next_idx, is_toc = self._parse_course_header(flat_lines, idx)
            if m and not is_toc:
                seen_body_course = True
                if current_course is not None:
                    courses.append(current_course)
                code = m.group("code").strip()
                name = (m.group("name") or "").strip()
                credits_info = (m.group("credits") or "").strip()
                if not name:
                    tail = (m.group("tail") or "").strip(" ,.-:")
                    name = tail or f"Học phần {code}"
                current_course = {
                    "code": code,
                    "name": name,
                    "credits": credits_info,
                    "header_line": combined,
                    "page_start": page_num,
                    "lines": [(page_num, combined)],
                }
                idx = next_idx
                continue

            if not seen_body_course:
                toc_lines.append((page_num, combined if m else line))
                idx = next_idx if m else idx + 1
            else:
                if current_course is not None:
                    current_course["lines"].append((page_num, line))
                idx += 1

        if current_course is not None:
            courses.append(current_course)

        # Fallback to RecursiveTextChunker if the PDF is TOC-only (no course description bodies)
        if not courses:
            return RecursiveTextChunker(
                chunk_size=self.max_chunk_size,
                document_title=self.document_title,
            ).chunk_pages(pages)

        chunks: list[dict[str, Any]] = []

        # Emit a single compact TOC chunk covering cover + TOC pages (never competing with body chunks)
        if toc_lines:
            toc_p_start = min(p for p, _ in toc_lines)
            toc_p_end = max(p for p, _ in toc_lines)
            # Keep cover lines + clean list of course entries without mid-line truncation
            toc_clean_lines = [l for _, l in toc_lines if l]
            toc_text_parts: list[str] = []
            running_len = 0
            for l in toc_clean_lines:
                if running_len + len(l) + 1 > self.max_chunk_size:
                    break
                toc_text_parts.append(l)
                running_len += len(l) + 1
            toc_body = "\n".join(toc_text_parts).strip()
            if toc_body:
                toc_ctx = f"{self.document_title} > Mục lục" if self.document_title else "Mục lục"
                chunks.append(
                    self._make_chunk(
                        chunk_index=len(chunks),
                        content=toc_body,
                        page_start=toc_p_start,
                        page_end=toc_p_end,
                        heading_path="Mục lục",
                        context=toc_ctx,
                        metadata={"chunk_type": "toc"},
                    )
                )

        # Emit clean per-course chunks
        for course in courses:
            code = course["code"]
            name = course["name"]
            course_label = f"[{code}] {name}"
            context_str = f"{self.document_title} > {course_label}" if self.document_title else course_label

            # Group lines into paragraphs with page tracking
            blocks: list[tuple[int, int, str]] = []
            cur_para: list[tuple[int, str]] = []
            for p_num, l in course["lines"]:
                if not l:
                    if cur_para:
                        blocks.append((
                            min(p for p, _ in cur_para),
                            max(p for p, _ in cur_para),
                            " ".join(t for _, t in cur_para).strip(),
                        ))
                        cur_para = []
                else:
                    # Keep header line as its own paragraph
                    if cur_para and len(cur_para) == 1 and cur_para[0][1] == course["header_line"]:
                        blocks.append((cur_para[0][0], cur_para[0][0], cur_para[0][1]))
                        cur_para = []
                    cur_para.append((p_num, l))
            if cur_para:
                blocks.append((
                    min(p for p, _ in cur_para),
                    max(p for p, _ in cur_para),
                    " ".join(t for _, t in cur_para).strip(),
                ))

            if not blocks:
                continue

            full_text = "\n\n".join(b for _, _, b in blocks).strip()
            full_p_start = min(ps for ps, _, _ in blocks)
            full_p_end = max(pe for _, pe, _ in blocks)

            if len(full_text) <= self.max_chunk_size and self.estimate_tokens(full_text) <= self.max_tokens:
                segments = [(full_p_start, full_p_end, full_text)]
            else:
                segments = self._split_long_course(course_label, blocks)

            for seg_start, seg_end, seg_text in segments:
                meta: dict[str, Any] = {
                    "chunk_type": "body",
                    "course_code": code,
                    "course_name": name,
                }
                if course["credits"]:
                    meta["credits_info"] = course["credits"]
                chunks.append(
                    self._make_chunk(
                        chunk_index=len(chunks),
                        content=seg_text,
                        page_start=seg_start,
                        page_end=seg_end,
                        heading_path=course_label,
                        context=context_str,
                        metadata=meta,
                    )
                )

        return chunks
