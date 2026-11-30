"""Markdown heading-aware chunker for crawled articles, notices, and structured guides."""

import re
from typing import Any

from api.core.config import settings
from api.services.rag.chunking.base import BaseChunker
from api.services.rag.chunking.recursive import RecursiveTextChunker

_MD_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*```")


class MarkdownHeaderChunker(BaseChunker):
    """Split Markdown documents along heading hierarchies (# -> ## -> ### -> ####) while preserving tables."""

    def __init__(
        self,
        document_title: str | None = None,
        max_chunk_size: int = settings.CHUNK_SIZE,
    ):
        self.document_title = document_title.strip() if document_title else None
        self.max_chunk_size = max(200, max_chunk_size)

    @staticmethod
    def has_markdown_headings(pages: list[dict[str, Any]]) -> bool:
        """Return True if any page contains at least one Markdown ATX heading outside fenced code blocks."""
        in_fence = False
        for page in pages:
            text = str(page.get("cleaned_text") or page.get("text") or "")
            for line in text.split("\n"):
                if _FENCE_RE.match(line):
                    in_fence = not in_fence
                    continue
                if not in_fence and _MD_HEADING_RE.match(line.strip()):
                    return True
        return False

    @staticmethod
    def _split_section_blocks(
        line_items: list[tuple[int, str]],
    ) -> list[tuple[int, int, str, list[tuple[int, str]]]]:
        """Group section lines into paragraph and Markdown-table blocks."""
        raw_blocks: list[list[tuple[int, str]]] = []
        current: list[tuple[int, str]] = []
        in_table = False

        def flush() -> None:
            nonlocal current, in_table
            if current:
                raw_blocks.append(current)
                current = []
            in_table = False

        for page_num, text in line_items:
            stripped = text.strip()
            if not stripped:
                flush()
                continue
            is_table_line = stripped.startswith("|")
            if is_table_line != in_table:
                flush()
                in_table = is_table_line
            current.append((page_num, stripped))

        flush()

        return [
            (min(p for p, _ in blk), max(p for p, _ in blk), "\n".join(t for _, t in blk).strip(), blk)
            for blk in raw_blocks
            if blk
        ]

    def chunk_pages(self, pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Chunk Markdown pages by heading hierarchy, preserving tables and section breadcrumbs."""
        if not self.has_markdown_headings(pages):
            return RecursiveTextChunker(
                chunk_size=self.max_chunk_size,
                document_title=self.document_title,
            ).chunk_pages(pages)

        chunks: list[dict[str, Any]] = []
        heading_stack: list[tuple[int, str]] = []
        section_lines: list[tuple[int, str]] = []

        def build_context() -> tuple[str, str, list[str]]:
            headings = [title for _, title in heading_stack]
            heading_path = " > ".join(headings)
            context_parts: list[str] = []
            if self.document_title:
                context_parts.append(self.document_title)
            for h in headings:
                if context_parts and h.lower() == context_parts[0].lower():
                    continue
                context_parts.append(h)
            return heading_path, " > ".join(context_parts), headings

        def flush_section() -> None:
            nonlocal section_lines
            if not section_lines:
                return
            items = section_lines
            section_lines = []

            blocks = self._split_section_blocks(items)
            if not blocks:
                return

            heading_path, context_str, headings = build_context()
            packed = self.pack_blocks(
                blocks,
                max_chunk_size=self.max_chunk_size,
                sep="\n\n",
                split_oversized=lambda _ps, _pe, _txt, p_items: self.split_oversized_paragraph_with_pages(
                    p_items, max_chunk_size=self.max_chunk_size, overlap=0
                ),
            )
            for p_start, p_end, body in packed:
                if not body.strip():
                    continue
                meta: dict[str, Any] = {
                    "page_start": p_start,
                    "page_end": p_end,
                    "chunk_type": "markdown_section",
                }
                if headings:
                    meta["headings"] = headings
                    meta["section"] = headings[-1]
                chunks.append(
                    self._make_chunk(
                        chunk_index=len(chunks),
                        content=body,
                        page_start=p_start,
                        page_end=p_end,
                        heading_path=heading_path,
                        context=context_str,
                        metadata=meta,
                    )
                )

        in_fence = False
        for page_data in pages:
            page_number = int(page_data.get("page_number", 1))
            text = str(page_data.get("cleaned_text") or page_data.get("text") or "")
            for raw_line in text.split("\n"):
                stripped = raw_line.strip()
                if _FENCE_RE.match(raw_line):
                    in_fence = not in_fence
                    section_lines.append((page_number, stripped))
                    continue

                if not in_fence:
                    if m := _MD_HEADING_RE.match(stripped):
                        flush_section()
                        level = len(m.group(1))
                        title = m.group(2).strip()
                        while heading_stack and heading_stack[-1][0] >= level:
                            heading_stack.pop()
                        if title:
                            heading_stack.append((level, title))
                        continue

                if not stripped:
                    if section_lines and section_lines[-1][1] != "":
                        section_lines.append((page_number, ""))
                else:
                    section_lines.append((page_number, stripped))

        flush_section()
        return chunks
