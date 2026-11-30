"""General-purpose recursive text chunker with table-awareness and clean section/sentence overlap."""

import re
from typing import Any

from api.core.config import settings
from api.services.rag.chunking.base import BaseChunker

_SECTION_BOUNDARY_RE = re.compile(
    r"^(?:\d+(?:\.\d+)*[.)]\s+|[a-z]\)\s+|[IVXLCDM]+\.\s+|[-•*+]\s+)"
)
_TRAILING_NOI_NHAN_RE = re.compile(r"(?:\n|^)Nơi\s+nhận\s*:?[\s\S]*$", re.IGNORECASE)


class RecursiveTextChunker(BaseChunker):
    """General-purpose chunker splitting pages into table-safe, section-aligned segments."""

    def __init__(
        self,
        chunk_size: int = settings.CHUNK_SIZE,
        chunk_overlap: int = settings.CHUNK_OVERLAP,
        document_title: str | None = None,
    ):
        self.chunk_size = max(50, chunk_size)
        self.chunk_overlap = max(0, min(chunk_overlap, self.chunk_size - 1))
        self.document_title = document_title.strip() if document_title else None

    def _trailing_overlap(self, chunk_text: str, next_para: str) -> str:
        """Compute sentence-aligned trailing overlap prefix, skipping tables or mid-sentence fragments."""
        if self.chunk_overlap <= 0 or len(chunk_text) <= self.chunk_overlap:
            return next_para
        # Never carry overlap out of or into a Markdown table
        last_line = chunk_text.rstrip().split("\n")[-1].strip()
        if last_line.startswith("|") or next_para.lstrip().startswith("|"):
            return next_para

        overlap_text = chunk_text[-self.chunk_overlap :]
        # Prefer starting overlap at a clean sentence or newline boundary
        aligned = None
        for sep in ("\n\n", "\n", ". ", "! ", "? "):
            pos = overlap_text.find(sep)
            if pos != -1 and pos + len(sep) < len(overlap_text):
                candidate = overlap_text[pos + len(sep) :].strip()
                if candidate and not candidate[0].islower():
                    aligned = candidate
                    break
        if not aligned:
            return next_para
        return f"{aligned}\n\n{next_para}".strip()

    @classmethod
    def _segment_pages_into_blocks(
        cls, pages: list[dict[str, Any]]
    ) -> list[tuple[int, int, str, bool, list[tuple[int, str]]]]:
        """Group page lines into atomic blocks: (page_start, page_end, text, is_table, line_items).

        Keeps contiguous Markdown table lines together across page breaks and breaks prose
        cleanly at numbered/lettered item boundaries (1., 2., a), b)).
        """
        raw_blocks: list[tuple[bool, list[tuple[int, str]]]] = []
        cur_lines: list[tuple[int, str]] = []
        in_table = False

        def flush() -> None:
            nonlocal cur_lines, in_table
            if cur_lines:
                raw_blocks.append((in_table, cur_lines))
                cur_lines = []
            in_table = False

        for page_data in pages:
            page_number = int(page_data.get("page_number", 1))
            text = str(page_data.get("cleaned_text") or page_data.get("text") or "")
            cleaned = re.sub(r"\r\n|\r", "\n", text)
            lines = cleaned.split("\n")

            for raw_line in lines:
                stripped = re.sub(r"[ \t]+", " ", raw_line).strip()
                if not stripped:
                    flush()
                    continue

                is_tbl_line = stripped.startswith("|")
                if is_tbl_line != in_table:
                    flush()
                    in_table = is_tbl_line
                elif not is_tbl_line and cur_lines and _SECTION_BOUNDARY_RE.match(stripped):
                    flush()

                cur_lines.append((page_number, stripped))

            # If a page ends mid-table and next page continues a table, keep in_table open;
            # for prose, insert a paragraph boundary only if last line ended a sentence.
            if not in_table and cur_lines and cur_lines[-1][1].endswith((".", "!", "?", ":", ";")):
                flush()

        flush()

        blocks: list[tuple[int, int, str, bool, list[tuple[int, str]]]] = []
        for is_tbl, items in raw_blocks:
            p_start = min(p for p, _ in items)
            p_end = max(p for p, _ in items)
            block_text = "\n".join(t for _, t in items).strip()
            if block_text:
                blocks.append((p_start, p_end, block_text, is_tbl, items))
        return blocks

    def chunk_pages(self, pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Chunk parsed pages preserving Markdown tables, section boundaries, and clean overlaps."""
        chunks: list[dict[str, Any]] = []
        context_str = self.document_title or ""

        def append_chunk(text: str, page_start: int, page_end: int, is_table: bool = False) -> None:
            meta: dict[str, Any] = {}
            if is_table or self.is_markdown_table(text):
                meta["chunk_type"] = "table"
            else:
                meta["chunk_type"] = "body"
            chunks.append(
                self._make_chunk(
                    len(chunks),
                    text,
                    page_start=page_start,
                    page_end=page_end,
                    context=context_str,
                    metadata=meta,
                )
            )

        blocks = self._segment_pages_into_blocks(pages)
        current_chunk = ""
        current_start = 1
        current_end = 1

        for p_start, p_end, block_text, is_tbl, line_items in blocks:
            if is_tbl:
                if len(block_text) > self.chunk_size:
                    if current_chunk:
                        append_chunk(current_chunk, current_start, current_end)
                        current_chunk = ""
                    for ts, te, tpart in self.split_markdown_table_with_pages(
                        line_items, max_chunk_size=self.chunk_size
                    ):
                        append_chunk(tpart, ts, te, is_table=True)
                    continue

                if not current_chunk:
                    current_chunk, current_start, current_end = block_text, p_start, p_end
                elif len(current_chunk) + len(block_text) + 2 <= self.chunk_size:
                    current_chunk = f"{current_chunk}\n\n{block_text}"
                    current_end = max(current_end, p_end)
                else:
                    append_chunk(current_chunk, current_start, current_end)
                    current_chunk, current_start, current_end = block_text, p_start, p_end
                continue

            # Prose / section block
            if not current_chunk:
                if len(block_text) <= self.chunk_size:
                    current_chunk, current_start, current_end = block_text, p_start, p_end
                else:
                    for ps, pe, part in self.split_oversized_paragraph_with_pages(
                        line_items, max_chunk_size=self.chunk_size, overlap=self.chunk_overlap
                    ):
                        append_chunk(part, ps, pe)
                continue

            if len(current_chunk) + len(block_text) + 2 <= self.chunk_size:
                current_chunk = f"{current_chunk}\n\n{block_text}"
                current_end = max(current_end, p_end)
                continue

            append_chunk(current_chunk, current_start, current_end)
            if len(block_text) > self.chunk_size:
                current_chunk = ""
                for ps, pe, part in self.split_oversized_paragraph_with_pages(
                    line_items, max_chunk_size=self.chunk_size, overlap=self.chunk_overlap
                ):
                    append_chunk(part, ps, pe)
            else:
                overlapped = self._trailing_overlap(current_chunk, block_text)
                if len(overlapped) <= self.chunk_size:
                    current_chunk = overlapped
                    current_start = p_start
                    current_end = p_end
                else:
                    current_chunk = block_text
                    current_start = p_start
                    current_end = p_end

        if current_chunk:
            append_chunk(current_chunk, current_start, current_end)

        # Trim trailing administrative 'Nơi nhận:' + signature block on the final chunk of notices
        if chunks:
            last_content = chunks[-1]["content"]
            stripped_last = _TRAILING_NOI_NHAN_RE.sub("", last_content).strip()
            if stripped_last and stripped_last != last_content:
                chunks[-1] = self._make_chunk(
                    chunk_index=chunks[-1]["chunk_index"],
                    content=stripped_last,
                    page_start=chunks[-1]["page_start"],
                    page_end=chunks[-1]["page_end"],
                    context=chunks[-1]["context"],
                    metadata=chunks[-1]["metadata"],
                )

        return self.postprocess_chunks(
            chunks,
            max_chunk_size=self.chunk_size,
            max_tokens=600,
            deduplicate=False,
        )
