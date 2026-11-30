"""Preprocessor & chunker for wide A0 academic schedule Gantt charts and normalized Excel/MD schedules."""

import re
from collections import defaultdict
from typing import Any

from api.core.config import settings
from api.services.rag.chunking.base import BaseChunker

_COHORT_CLEAN_RE = re.compile(r"[*_`]+")
_COHORT_CODE_RE = re.compile(r"\b(K\d{2}|THS|LT|NCS)\b", re.IGNORECASE)

# Default HUCE A0 schedule symbol legend (augmented by any legend parsed from footer notes)
_DEFAULT_SYMBOL_LEGEND: dict[str, str] = {
    "T": "Thi hết học phần",
    "Z": "Dự trữ",
    "-": "Học online",
    "D": "Đồ án môn học",
    "X": "Thực tập + tham quan",
    "Δ": "Bảo vệ ĐATN",
    "S": "Chấm sơ khảo / Xét giao ĐATN",
    "Q": "GDQP & An ninh",
    "ĐK": "Đăng ký và đóng học phí",
    "O": "Bảo vệ / Tổng kết",
    "TK": "Thiết kế ý tưởng",
}


class ScheduleTableChunker(BaseChunker):
    """Normalizes wide 52-week A0 Gantt schedules or structured Excel/MD schedules into cohort-tagged chunks."""

    def __init__(
        self,
        document_title: str | None = None,
        max_chunk_size: int = settings.CHUNK_SIZE,
        max_tokens: int = 450,
    ):
        self.document_title = document_title.strip() if document_title else None
        self.max_chunk_size = max(400, max_chunk_size)
        self.max_tokens = max(150, max_tokens)

    @classmethod
    def has_schedule_gantt_structure(cls, pages: list[dict[str, Any]]) -> bool:
        """Return True when pages contain a HUCE academic schedule table (wide Gantt or normalized)."""
        for page in pages:
            text = str(page.get("cleaned_text") or page.get("text") or "")
            for line in text.split("\n"):
                stripped = line.strip()
                if not (stripped.startswith("|") and stripped.endswith("|")):
                    continue
                upper = stripped.upper()
                has_cohort_col = "KHÓA" in upper
                has_major_col = "NGÀNH" in upper or "CHUYÊN NGÀNH" in upper
                if not (has_cohort_col and has_major_col):
                    continue
                col_count = stripped.count("|") - 1
                is_wide_gantt = col_count >= 15
                is_normalized_schedule = any(
                    kw in upper for kw in ("HK1", "HK 1", "HỌC KỲ I", "HỌC KỲ 1", "THI HK", "NGHỈ TẾT")
                )
                if is_wide_gantt or is_normalized_schedule:
                    return True
        return False

    @staticmethod
    def _split_row_cells(line: str) -> list[str]:
        inner = line.strip()
        if inner.startswith("|"):
            inner = inner[1:]
        if inner.endswith("|"):
            inner = inner[:-1]
        return [c.strip() for c in inner.split("|")]

    @staticmethod
    def _is_separator_row(cells: list[str]) -> bool:
        return bool(cells) and all(re.fullmatch(r":?-{2,}:?", c) or c == "" for c in cells)

    @staticmethod
    def _normalize_cohort(raw: str) -> str | None:
        cleaned = _COHORT_CLEAN_RE.sub("", raw).strip()
        if not cleaned:
            return None
        m = _COHORT_CODE_RE.search(cleaned)
        if m:
            return m.group(1).upper()
        return cleaned

    @staticmethod
    def _parse_legend(footer_lines: list[str]) -> dict[str, str]:
        legend = dict(_DEFAULT_SYMBOL_LEGEND)
        for line in footer_lines:
            m = re.match(r"^[-•*]?\s*([A-ZĐΔ\-]{1,4})\s*:\s*(.+)$", line.strip())
            if m:
                sym = m.group(1).strip()
                desc = m.group(2).strip()
                if sym and desc and len(desc) <= 80:
                    legend[sym] = desc
        return legend

    @classmethod
    def _compress_week_events(
        cls,
        week_cells: list[tuple[int, str]],
        legend: dict[str, str],
    ) -> list[str]:
        """Group consecutive weeks with the same non-empty symbol/event into concise ranges."""
        filtered: list[tuple[int, str]] = []
        for wk, raw_val in week_cells:
            val = _COHORT_CLEAN_RE.sub("", raw_val).strip()
            if not val or val in (":", ".", "|"):
                continue
            filtered.append((wk, val))

        if not filtered:
            return []

        ranges: list[tuple[int, int, str]] = []
        for wk, val in filtered:
            if ranges and ranges[-1][2] == val and wk == ranges[-1][1] + 1:
                ranges[-1] = (ranges[-1][0], wk, val)
            else:
                ranges.append((wk, wk, val))

        formatted: list[str] = []
        for w_start, w_end, val in ranges:
            wk_label = f"Tuần {w_start}" if w_start == w_end else f"Tuần {w_start}-{w_end}"
            desc = legend.get(val)
            if desc and len(val) <= 3:
                formatted.append(f"{wk_label}: {desc} ({val})")
            else:
                formatted.append(f"{wk_label}: {val}")
        return formatted

    def chunk_pages(self, pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Normalize Gantt/structured schedule tables into clean, cohort-grouped chunks."""
        header_lines: list[tuple[int, str]] = []
        table_rows: list[tuple[int, list[str]]] = []
        footer_lines: list[tuple[int, str]] = []
        seen_table = False

        for page in pages:
            page_num = int(page.get("page_number", 1))
            raw = str(page.get("cleaned_text") or page.get("text") or "")
            for line in raw.split("\n"):
                stripped = line.strip()
                if not stripped:
                    continue
                if stripped.startswith("|") and stripped.endswith("|"):
                    seen_table = True
                    table_rows.append((page_num, self._split_row_cells(stripped)))
                else:
                    if not seen_table:
                        header_lines.append((page_num, stripped))
                    else:
                        footer_lines.append((page_num, stripped))

        if not table_rows:
            return []

        # Identify header row & determine whether this is a wide Gantt table or normalized table
        first_header = table_rows[0][1]
        col_count = len(first_header)
        is_wide_gantt = col_count >= 15
        legend = self._parse_legend([l for _, l in footer_lines])

        # Detect week column mapping for wide Gantt tables
        week_col_map: dict[int, int] = {}
        data_start_idx = 1
        for idx, (_, cells) in enumerate(table_rows[:6]):
            if self._is_separator_row(cells):
                data_start_idx = max(data_start_idx, idx + 1)
                continue
            if not is_wide_gantt:
                continue
            joined_upper = " ".join(cells).upper()
            if "TUẦN" in joined_upper:
                for c_idx, cell in enumerate(cells):
                    if cell.isdigit() and 1 <= int(cell) <= 54:
                        week_col_map[c_idx] = int(cell)
                data_start_idx = max(data_start_idx, idx + 1)
            elif "NGÀY BĐ" in joined_upper or "SỐ LỚP" in joined_upper or "SỐ HỘP" in joined_upper:
                data_start_idx = max(data_start_idx, idx + 1)

        if is_wide_gantt and not week_col_map:
            # Fallback: infer week numbers starting from first numeric header column
            for c_idx, cell in enumerate(first_header):
                if cell.isdigit() and 1 <= int(cell) <= 54:
                    week_col_map[c_idx] = int(cell)
            if not week_col_map:
                # Assume columns 3..col_count-1 correspond to weeks 1..N
                for offset, c_idx in enumerate(range(3, col_count), start=1):
                    week_col_map[c_idx] = offset

        # Fill-down KHÓA column and build normalized per-row summaries grouped by cohort
        grouped_by_cohort: dict[str, list[tuple[int, str, str]]] = defaultdict(list)
        current_cohort = "Chung"
        doc_header_text = "\n".join(l for _, l in header_lines).strip()
        header_cohorts = list(dict.fromkeys(m.upper() for m in _COHORT_CODE_RE.findall(doc_header_text)))

        for page_num, cells in table_rows[data_start_idx:]:
            if self._is_separator_row(cells):
                continue
            # Skip repeated header / sub-header rows inside multi-page tables
            row_upper = " ".join(cells[:4]).upper()
            if "KHÓA" in row_upper and "NGÀNH" in row_upper:
                continue
            if any(skip_kw in row_upper for skip_kw in ("NGÀY BĐ", "TUẦN", "SỐ LỚP", "SỐ HỘP")) and not cells[1]:
                continue

            raw_cohort = cells[0] if len(cells) > 0 else ""
            raw_major = _COHORT_CLEAN_RE.sub("", cells[1]).strip() if len(cells) > 1 else ""
            if raw_cohort:
                parsed_cohort = self._normalize_cohort(raw_cohort)
                if parsed_cohort:
                    current_cohort = parsed_cohort
            elif raw_major:
                # Sometimes cohort appears inside the major cell like "K66 (trừ CP, F, E, V)" or "2407.X67"
                inline_c = _COHORT_CODE_RE.search(raw_major)
                if inline_c and current_cohort == "Chung":
                    current_cohort = inline_c.group(1).upper()

            if is_wide_gantt:
                week_cells = [
                    (wk, cells[c_idx])
                    for c_idx, wk in sorted(week_col_map.items())
                    if c_idx < len(cells)
                ]
                events = self._compress_week_events(week_cells, legend)
                if not raw_major and not events:
                    continue
                major_label = raw_major or "Các lớp chung"
                event_str = "; ".join(events) if events else "Theo kế hoạch học kỳ chuẩn (xem ghi chú chung)"
                line_summary = f"- Khóa {current_cohort} | Ngành/Chuyên ngành: {major_label} | Lịch: {event_str}"
                grouped_by_cohort[current_cohort].append((page_num, major_label, line_summary))
            else:
                # Normalized Excel / Markdown schedule table (e.g. Khóa | Ngành | HK1 | Thi HK1 | ...)
                if not raw_major and not any(cells[2:]):
                    continue
                major_label = raw_major or "Các lớp chung"
                kv_parts = []
                for c_idx in range(2, min(len(first_header), len(cells))):
                    col_name = first_header[c_idx].strip()
                    val = cells[c_idx].strip()
                    if col_name and val:
                        kv_parts.append(f"{col_name}: {val}")
                detail = "; ".join(kv_parts) if kv_parts else "Theo kế hoạch chung"
                line_summary = f"- Khóa {current_cohort} | Ngành/Chuyên ngành: {major_label} | {detail}"
                grouped_by_cohort[current_cohort].append((page_num, major_label, line_summary))

        chunks: list[dict[str, Any]] = []

        # 1. Emit cohort-grouped normalized schedule chunks (never > max_tokens, 100% tagged with cohort)
        for cohort, rows in grouped_by_cohort.items():
            buf_lines: list[str] = []
            buf_majors: list[str] = []
            buf_pages: list[int] = []
            cohort_header = f"Kế hoạch giảng dạy và học tập - Khóa {cohort}:"

            def flush_cohort_chunk() -> None:
                if not buf_lines:
                    return
                body = f"{cohort_header}\n" + "\n".join(buf_lines)
                ctx = f"{self.document_title} > Khóa {cohort}" if self.document_title else f"Khóa {cohort}"
                meta: dict[str, Any] = {
                    "chunk_type": "table",
                    "cohorts": [cohort] if _COHORT_CODE_RE.fullmatch(cohort) else (header_cohorts or []),
                    "majors": buf_majors[:12],
                }
                chunks.append(
                    self._make_chunk(
                        chunk_index=len(chunks),
                        content=body,
                        page_start=min(buf_pages),
                        page_end=max(buf_pages),
                        heading_path=f"Khóa {cohort}",
                        context=ctx,
                        metadata=meta,
                    )
                )
                buf_lines.clear()
                buf_majors.clear()
                buf_pages.clear()

            for p_num, major, line_summary in rows:
                candidate = f"{cohort_header}\n" + "\n".join([*buf_lines, line_summary])
                if buf_lines and (
                    len(candidate) > self.max_chunk_size
                    or self.estimate_tokens(candidate) > self.max_tokens
                ):
                    flush_cohort_chunk()
                buf_lines.append(line_summary)
                buf_majors.append(major)
                buf_pages.append(p_num)

            flush_cohort_chunk()

        # 2. Emit overview + footer notes chunk (dates, holidays, exam/registration milestones, legend)
        note_parts = []
        if doc_header_text:
            note_parts.append(doc_header_text)
        if footer_lines:
            note_parts.append("\n".join(l for _, l in footer_lines))
        if note_parts:
            note_body = "\n\n".join(note_parts).strip()
            note_pages = [p for p, _ in header_lines] + [p for p, _ in footer_lines]
            ctx = (
                f"{self.document_title} > Ghi chú & Mốc sự kiện chung"
                if self.document_title
                else "Ghi chú & Mốc sự kiện chung"
            )
            meta_note: dict[str, Any] = {"chunk_type": "body"}
            if header_cohorts:
                meta_note["cohorts"] = header_cohorts[:8]
            chunks.append(
                self._make_chunk(
                    chunk_index=len(chunks),
                    content=note_body,
                    page_start=min(note_pages) if note_pages else 1,
                    page_end=max(note_pages) if note_pages else 1,
                    heading_path="Ghi chú & Mốc sự kiện chung",
                    context=ctx,
                    metadata=meta_note,
                )
            )

        return chunks
