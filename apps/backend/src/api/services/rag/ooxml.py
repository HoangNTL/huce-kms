"""Zero-dependency OOXML (.docx, .xlsx) text and Markdown table extractors using Python stdlib."""

import io
import posixpath
import re
import zipfile
from xml.etree import ElementTree as ET

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_X_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

_HEADING_STYLE_RE = re.compile(r"heading\s*([1-4])", re.IGNORECASE)
_COL_REF_RE = re.compile(r"^([A-Z]+)\d+$")
_MAX_OOXML_UNCOMPRESSED_BYTES = 100 * 1024 * 1024


def _read_zip_member_bounded(
    zf: zipfile.ZipFile, member_path: str, budget: list[int]
) -> bytes:
    """Read a ZIP member incrementally while guarding against zip-bomb uncompressed expansion."""
    info = zf.getinfo(member_path)
    if info.file_size > budget[0]:
        raise ValueError(
            f"OOXML entry '{member_path}' exceeds maximum allowed uncompressed size."
        )
    chunks: list[bytes] = []
    total = 0
    with zf.open(member_path, "r") as fp:
        while chunk := fp.read(min(65536, budget[0] - total + 1)):
            total += len(chunk)
            if total > budget[0]:
                raise ValueError(
                    f"OOXML entry '{member_path}' exceeded uncompressed size limit."
                )
            chunks.append(chunk)
    budget[0] -= total
    return b"".join(chunks)


def _w_tag(name: str) -> str:
    return f"{{{_W_NS}}}{name}"


def _x_tag(name: str) -> str:
    return f"{{{_X_NS}}}{name}"


def _extract_docx_paragraph_text(p_elem: ET.Element) -> str:
    parts: list[str] = []
    for node in p_elem.iter():
        tag = node.tag
        if tag == _w_tag("t") and node.text:
            parts.append(node.text)
        elif tag == _w_tag("tab"):
            parts.append(" ")
        elif tag in (_w_tag("br"), _w_tag("cr")):
            parts.append("\n")
    return re.sub(r"[ \t]+", " ", "".join(parts)).strip()


def _format_markdown_table(rows: list[list[str]]) -> str:
    cleaned_rows = [
        [re.sub(r"\s+", " ", cell).strip().replace("|", "\\|") for cell in row]
        for row in rows
        if any(cell.strip() for cell in row)
    ]
    if not cleaned_rows:
        return ""
    col_count = max(len(r) for r in cleaned_rows)
    if col_count == 0:
        return ""
    padded = [r + [""] * (col_count - len(r)) for r in cleaned_rows]
    header = "| " + " | ".join(padded[0]) + " |"
    sep = "| " + " | ".join("---" for _ in range(col_count)) + " |"
    body = ["| " + " | ".join(r) + " |" for r in padded[1:]]
    return "\n".join([header, sep, *body])


def extract_docx_markdown(file_bytes: bytes) -> list[dict[str, int | str]]:
    """Extract paragraphs, headings, and Markdown tables from a .docx archive."""
    budget = [_MAX_OOXML_UNCOMPRESSED_BYTES]
    with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("Invalid .docx archive: missing word/document.xml")
        xml_bytes = _read_zip_member_bounded(zf, "word/document.xml", budget)

    root = ET.fromstring(xml_bytes)
    body = root.find(_w_tag("body"))
    if body is None:
        return []

    blocks: list[str] = []
    for child in body:
        if child.tag == _w_tag("p"):
            text = _extract_docx_paragraph_text(child)
            if not text:
                continue
            p_pr = child.find(_w_tag("pPr"))
            p_style = p_pr.find(_w_tag("pStyle")) if p_pr is not None else None
            style_val = p_style.attrib.get(_w_tag("val"), "") if p_style is not None else ""
            if m := _HEADING_STYLE_RE.search(style_val):
                level = int(m.group(1))
                blocks.append(f"{'#' * level} {text}")
            elif p_pr is not None and p_pr.find(_w_tag("numPr")) is not None and not re.match(r"^(?:[-•*]|\d+[.)])", text):
                blocks.append(f"- {text}")
            else:
                blocks.append(text)
        elif child.tag == _w_tag("tbl"):
            table_rows: list[list[str]] = []
            for tr in child.findall(_w_tag("tr")):
                row_cells: list[str] = []
                for tc in tr.findall(_w_tag("tc")):
                    cell_paras = [_extract_docx_paragraph_text(p) for p in tc.findall(_w_tag("p"))]
                    row_cells.append("; ".join(p for p in cell_paras if p))
                table_rows.append(row_cells)
            if md_table := _format_markdown_table(table_rows):
                blocks.append(md_table)

    full_text = "\n\n".join(blocks).strip()
    return [{"page_number": 1, "text": full_text}] if full_text else []


def _col_letters_to_index(col: str) -> int:
    idx = 0
    for ch in col:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _load_xlsx_shared_strings(zf: zipfile.ZipFile, budget: list[int]) -> list[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    root = ET.fromstring(_read_zip_member_bounded(zf, "xl/sharedStrings.xml", budget))
    strings: list[str] = []
    for si in root.findall(_x_tag("si")):
        parts = [t.text or "" for t in si.iter(_x_tag("t"))]
        strings.append("".join(parts))
    return strings


def _normalize_xlsx_rel_target(target: str, names: set[str]) -> str | None:
    cleaned = target.strip().replace("\\", "/")
    if not cleaned:
        return None
    if cleaned.startswith("/"):
        cand = posixpath.normpath(cleaned.lstrip("/"))
        return cand if cand in names else None
    cand = posixpath.normpath(posixpath.join("xl", cleaned))
    if cand in names:
        return cand
    if not cand.startswith("xl/"):
        prefixed = posixpath.normpath(posixpath.join("xl", cand.lstrip("./")))
        if prefixed in names:
            return prefixed
    return None


def _load_xlsx_sheet_entries(zf: zipfile.ZipFile, budget: list[int]) -> list[tuple[str, str]]:
    """Return ordered list of (sheet_name, archive_path) pairs."""
    names = set(zf.namelist())
    if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
        wb_root = ET.fromstring(_read_zip_member_bounded(zf, "xl/workbook.xml", budget))
        rels_root = ET.fromstring(_read_zip_member_bounded(zf, "xl/_rels/workbook.xml.rels", budget))
        rel_map: dict[str, str] = {}
        for rel in rels_root:
            rid = rel.attrib.get("Id")
            target = rel.attrib.get("Target", "")
            if rid and target:
                if resolved := _normalize_xlsx_rel_target(target, names):
                    rel_map[rid] = resolved
        sheets: list[tuple[str, str]] = []
        for sheet_el in wb_root.findall(f".//{_x_tag('sheet')}"):
            title = sheet_el.attrib.get("name", "Sheet")
            rid = sheet_el.attrib.get(f"{{{_REL_NS}}}id", "")
            target_path = rel_map.get(rid)
            if target_path and target_path in names:
                sheets.append((title, target_path))
        if sheets:
            return sheets

    fallback = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
    return [(f"Sheet {i + 1}", path) for i, path in enumerate(fallback)]


def _read_xlsx_cell_value(cell: ET.Element, shared_strings: list[str]) -> str:
    cell_type = cell.attrib.get("t", "")
    if cell_type == "inlineStr":
        return "".join(t.text or "" for t in cell.iter(_x_tag("t"))).strip()
    val_el = cell.find(_x_tag("v"))
    if val_el is None or val_el.text is None:
        return ""
    raw = val_el.text.strip()
    if cell_type == "s":
        try:
            return shared_strings[int(raw)].strip()
        except (ValueError, IndexError):
            return raw
    if cell_type == "b":
        return "TRUE" if raw == "1" else "FALSE"
    return raw


def extract_xlsx_markdown(file_bytes: bytes) -> list[dict[str, int | str]]:
    """Extract each worksheet from an .xlsx archive as a Markdown table page."""
    budget = [_MAX_OOXML_UNCOMPRESSED_BYTES]
    with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
        shared_strings = _load_xlsx_shared_strings(zf, budget)
        sheet_entries = _load_xlsx_sheet_entries(zf, budget)
        if not sheet_entries:
            raise ValueError("Invalid .xlsx archive: no worksheets found")

        pages: list[dict[str, int | str]] = []
        for idx, (sheet_name, sheet_path) in enumerate(sheet_entries, start=1):
            ws_root = ET.fromstring(_read_zip_member_bounded(zf, sheet_path, budget))
            rows: list[list[str]] = []
            for row_el in ws_root.findall(f".//{_x_tag('row')}"):
                cell_map: dict[int, str] = {}
                max_col = -1
                for col_seq, cell in enumerate(row_el.findall(_x_tag("c"))):
                    ref = cell.attrib.get("r", "")
                    if m := _COL_REF_RE.match(ref):
                        col_idx = _col_letters_to_index(m.group(1))
                    else:
                        col_idx = col_seq
                    val = _read_xlsx_cell_value(cell, shared_strings)
                    if val:
                        cell_map[col_idx] = val
                        max_col = max(max_col, col_idx)
                if max_col >= 0:
                    rows.append([cell_map.get(c, "") for c in range(max_col + 1)])

            if md_table := _format_markdown_table(rows):
                pages.append({"page_number": idx, "text": f"## {sheet_name}\n\n{md_table}"})

    return pages
