"""Shared structural & heading regex patterns for Vietnamese/English academic documents."""

import re
import unicodedata

CHAPTER_PATTERN = re.compile(
    r"^(?:CHƯƠNG|Chương)\s+([IVXLCDM\d]+)(?:\s*[:.\-]\s*(.*))?$", re.MULTILINE
)
SECTION_PATTERN = re.compile(
    r"^(?:MỤC|Mục)\s+(\d+)(?:\s*[:.\-]\s*(.*))?$", re.MULTILINE
)
ARTICLE_PATTERN = re.compile(
    r"^(?:ĐIỀU|Điều)\s+(\d+)(?:\s*[:.\-]\s*(.*))?$", re.MULTILINE
)
APPENDIX_PATTERN = re.compile(
    r"^(PHỤ LỤC|Phụ lục|APPENDIX|Appendix)\s+([IVXLCDM\d]+)(?:\s*[:.\-]\s*(.*))?$",
    re.MULTILINE,
)
REGULATION_START_PATTERN = re.compile(
    r"^(?:(?:ĐIỀU\s+CHỈNH|SỬA\s+ĐỔI(?:,\s*BỔ\s+SUNG)?)\s+)?QUY\s+CHẾ(?:\s+[A-ZÀ-ỸĐ0-9\s,.\-()]+)?$"
)
ATTACHED_FORM_PATTERN = re.compile(
    r"^(?:PHIẾU|MẪU|BIỂU\s+MẪU|BẢNG\s+(?:ĐÁNH\s+GIÁ|TỔNG\s+HỢP|THEO\s+DÕI|KÊ\s+KHAI))\s+[A-ZÀ-ỸĐ0-9\s,.\-()]{6,}$"
)
ATTACHMENT_META_PATTERN = re.compile(
    r"^\((?:Kèm theo|Ban hành kèm theo|Issued under|Attached to)\s+(?:Quyết định|Decision)\b",
    re.IGNORECASE,
)
TABLE_CAPTION_PATTERN = re.compile(
    r"^(?:Ma trận\b|Bảng\b|Correlation between\b|Table\s+\d*\b)",
    re.IGNORECASE,
)

CLAUSE_OR_LIST_PATTERN = re.compile(r"^(?:\d+(?:\.\d+)*\.\s|[a-z]\)\s|[-•*–]\s|\|)")
CLAUSE_NO_PATTERN = re.compile(r"^(\d+)\.\s", re.MULTILINE)
SUB_ITEM_BREAK_PATTERN = re.compile(r"^(?:\d+(?:\.\d+)*\.\s|[a-z]\)\s|(?:UGA|ULO)\d+\s*[:.])")

# Shared cleaner patterns to prevent merging structural headings/list items on soft breaks
STRUCTURAL_LINE_RE = re.compile(
    r"^(?:[-•*–]\s+|\d+(?:\.\d+)*[.)]\s+|[a-z]\)\s+|[IVXLCDM]+\.\s+|"
    r"(?:UGA|ULO|TC)\d*\b|"
    r"(?:CHƯƠNG|Chương|MỤC|Mục|ĐIỀU|Điều|PHỤ LỤC|Phụ lục|APPENDIX|Appendix|"
    r"Criterion|Tiêu chuẩn|Nơi nhận)\b)"
)
HEADING_LINE_RE = re.compile(
    r"^(?:CHƯƠNG|Chương|MỤC|Mục|ĐIỀU|Điều|PHỤ LỤC|Phụ lục|APPENDIX|Appendix)\b|"
    r"^\d+(?:\.\d+)*\.\s+[^\n]{1,120}$"
)


def strip_markdown_markers(line: str) -> str:
    """Strip Markdown heading (#) and emphasis (**, __, `) markers for structural matching."""
    cleaned = re.sub(r"^#{1,6}\s*", "", line.strip())
    return re.sub(r"[*_`]+", "", cleaned).strip()


VN_ACCENTED_LOWER = (
    "àáảãạăằắẳẵặâầấẩẫậ"
    "èéẻẽẹêềếểễệ"
    "ìíỉĩị"
    "òóỏõọôồốổỗộơờớởỡợ"
    "ùúủũụưừứửữự"
    "ỳýỷỹỵ"
)
VN_ACCENTED_ALL = f"{VN_ACCENTED_LOWER}{VN_ACCENTED_LOWER.upper()}đĐ"
_VN_DIACRITIC_CHAR_RE = re.compile(rf"[{VN_ACCENTED_ALL}]")
BULLET_OR_ITEM_RE = re.compile(r"^(?:[-•*–]\s+|\d+[.)]\s+|[a-z]\)\s+)")
BARE_PAGE_NUMBER_RE = re.compile(r"^\s*\d{1,4}\s*$")
REPEATED_COMMA_RE = re.compile(r"(?:\s*,\s*){2,}")
# Collapse form fill-in dotted blanks (e.g. "……", "......", "……….…..") while keeping single "…" or "..."
FORM_BLANK_RE = re.compile(r"(?:…{2,}|(?<!\.)\.{4,})[….]*(?:[ \t]+(?:…{2,}|(?<!\.)\.{3,})[….]*)*")
_PUA_BULLET_TRANSLATION = str.maketrans({
    "\uf02b": "-",  # Symbol font '+' bullet
    "\uf02d": "-",  # Symbol font '-' bullet
    "\uf0a7": "-",  # Wingdings square bullet
    "\uf0a8": "-",  # Wingdings hollow square bullet
    "\uf0b7": "-",  # Symbol font round bullet
    "\uf076": "-",  # Wingdings diamond bullet
    "\uf0be": "-",  # Symbol horizontal bar
    "\uf0d8": "-",  # Wingdings arrow bullet
    "\uf0fc": "-",  # Wingdings checkmark bullet
    "\uf0fe": "-",  # Wingdings checked box bullet
})


def sanitize_pdf_symbols(text: str) -> str:
    """Normalize zero-width chars, translate Wingdings/Symbol PUA bullets, and strip unknown PUA glyphs."""
    if not text:
        return ""
    cleaned = re.sub(r"[\u200b-\u200d\ufeff\u00ad]", "", text).translate(_PUA_BULLET_TRANSLATION)
    return re.sub(r"[\ue000-\uf8ff]", "", cleaned)

CEREMONIAL_BOILERPLATE_PATTERNS = (
    re.compile(r"^\s*CỘNG\s+H[ÒO][ÀA]\s+XÃ\s+HỘI\s+CHỦ\s+NGHĨA\s+VIỆT\s+NAM\s*$", re.IGNORECASE),
    re.compile(r"^\s*Độc\s+lập\s*[–\-—]+\s*Tự\s+do\s*[–\-—]+\s*Hạnh\s+phúc\s*$", re.IGNORECASE),
)
DOC_NUMBER_RE = re.compile(
    r"\bSố\s*(?::\s*([A-Za-z0-9À-Ỹ\-_/]+(?:\s*/\s*[A-Za-z0-9À-Ỹ\-_/]+)?)|\s+(\d+\s*/\s*[A-Za-z0-9À-Ỹ\-_/]+))",
    re.IGNORECASE,
)
ISSUED_DATE_RE = re.compile(
    r"ngày\s+(\d{1,2})\s+tháng\s+(\d{1,2})\s+năm\s+(\d{4})", re.IGNORECASE
)


def extract_admin_metadata(text: str) -> dict[str, str]:
    """Extract normalized `doc_number` and `issued_date` (DD/MM/YYYY) from header/preamble text."""
    result: dict[str, str] = {}
    if not text:
        return result
    if num_match := DOC_NUMBER_RE.search(text):
        raw_num = (num_match.group(1) or num_match.group(2) or "").strip()
        clean_num = re.sub(r"\s*/\s*", "/", raw_num)
        if clean_num and not clean_num.startswith("/"):
            result["doc_number"] = clean_num
    if date_match := ISSUED_DATE_RE.search(text):
        day, month, year = date_match.groups()
        result["issued_date"] = f"{int(day):02d}/{int(month):02d}/{year}"
    return result


def detect_language(text: str) -> str | None:
    """Detect primary language ('vi' or 'en') using Vietnamese diacritic density; None if indeterminate."""
    if not text or not text.strip():
        return None
    vn_chars = len(_VN_DIACRITIC_CHAR_RE.findall(text))
    ascii_letters = sum(1 for ch in text if ("a" <= ch <= "z") or ("A" <= ch <= "Z"))
    total_alpha = vn_chars + ascii_letters
    if total_alpha == 0:
        return None
    # Require >= 8% diacritic density on longer passages so English chunks quoting a Vietnamese title stay 'en'
    if vn_chars >= 2 and (total_alpha < 80 or (vn_chars / total_alpha) >= 0.08):
        return "vi"
    if ascii_letters >= 6:
        return "en"
    return None


_COHORT_RE = re.compile(r"\b(?:khóa\s*|k)(5[5-9]|6[0-9]|7[0-9]|8[0-5])\b", re.IGNORECASE)
_ACADEMIC_YEAR_RE = re.compile(r"\b(?:năm\s+học\s+)?(20[1-3]\d)\s*[-–/]\s*(20[1-3]\d)\b", re.IGNORECASE)
_EXPLICIT_YEAR_RE = re.compile(r"\b(20(?:1[5-9]|2[0-9]|3[0-5]))\b")


def extract_scope_metadata(text: str) -> dict[str, list[str]]:
    """Extract cohort (e.g. K67, K68), academic year (2025-2026), and calendar years from text."""
    if not text or not text.strip():
        return {}

    cohorts: list[str] = []
    seen_cohorts: set[str] = set()
    for m in _COHORT_RE.finditer(text):
        code = f"K{m.group(1)}"
        if code not in seen_cohorts:
            seen_cohorts.add(code)
            cohorts.append(code)

    academic_years: list[str] = []
    seen_ay: set[str] = set()
    for m in _ACADEMIC_YEAR_RE.finditer(text):
        y1, y2 = int(m.group(1)), int(m.group(2))
        if y2 == y1 + 1:
            ay = f"{y1}-{y2}"
            if ay not in seen_ay:
                seen_ay.add(ay)
                academic_years.append(ay)

    years: list[str] = []
    seen_years: set[str] = set()
    for m in _EXPLICIT_YEAR_RE.finditer(text):
        yr = m.group(1)
        if yr not in seen_years:
            seen_years.add(yr)
            years.append(yr)

    scope: dict[str, list[str]] = {}
    if cohorts:
        scope["cohorts"] = cohorts[:8]
    if academic_years:
        scope["academic_years"] = academic_years[:6]
    if years:
        scope["years"] = years[:8]
    return scope


# Unambiguous HUCE institutional & academic abbreviations (lowercase key -> canonical Vietnamese expansion)
HUCE_ABBREVIATIONS: dict[str, str] = {
    "huce": "Trường Đại học Xây dựng Hà Nội",
    "đhxdhn": "Trường Đại học Xây dựng Hà Nội",
    "đhxd": "Trường Đại học Xây dựng",
    "nuce": "Trường Đại học Xây dựng Hà Nội",
    "bgdđt": "Bộ Giáo dục và Đào tạo",
    "bgh": "Ban Giám hiệu",
    "qlđt": "Quản lý đào tạo",
    "ctct&qlsv": "Công tác chính trị và Quản lý sinh viên",
    "ctct-qlsv": "Công tác chính trị và Quản lý sinh viên",
    "ctct": "Công tác chính trị và Quản lý sinh viên",
    "qlsv": "Quản lý sinh viên",
    "tccb": "Tổ chức cán bộ",
    "khtc": "Kế hoạch tài chính",
    "khcn": "Khoa học và Công nghệ",
    "kt&đbcl": "Khảo thí và Đảm bảo chất lượng",
    "ktđbcl": "Khảo thí và Đảm bảo chất lượng",
    "tt&ts": "Truyền thông và Tuyển sinh",
    "cntt": "Công nghệ thông tin",
    "đatn": "Đồ án tốt nghiệp",
    "kltn": "Khóa luận tốt nghiệp",
    "ctđt": "Chương trình đào tạo",
    "cđr": "Chuẩn đầu ra",
    "đtbtl": "Điểm trung bình tích lũy",
    "đtbhk": "Điểm trung bình học kỳ",
    "đrl": "Điểm rèn luyện",
    "tc": "tín chỉ",
    "hp": "học phần",
    "hk": "học kỳ",
    "sv": "sinh viên",
    "gv": "giảng viên",
    "ncs": "nghiên cứu sinh",
    "nckh": "Nghiên cứu khoa học",
    "hbkkht": "Học bổng khuyến khích học tập",
    "hbkk": "Học bổng khuyến khích học tập",
    "cntn": "Công nhận tốt nghiệp",
    "vlvh": "Vừa làm vừa học",
    "đhcq": "Đại học chính quy",
    "gdtc": "Giáo dục thể chất",
    "gdqp": "Giáo dục quốc phòng và an ninh",
    # Common unaccented / chat-style Vietnamese abbreviations
    "dhxdhn": "Trường Đại học Xây dựng Hà Nội",
    "dhxd": "Trường Đại học Xây dựng",
    "bgddt": "Bộ Giáo dục và Đào tạo",
    "qldt": "Quản lý đào tạo",
    "ktdbcl": "Khảo thí và Đảm bảo chất lượng",
    "datn": "Đồ án tốt nghiệp",
    "ctdt": "Chương trình đào tạo",
    "cdr": "Chuẩn đầu ra",
    "dtbtl": "Điểm trung bình tích lũy",
    "dtbhk": "Điểm trung bình học kỳ",
    "drl": "Điểm rèn luyện",
    "dhcq": "Đại học chính quy",
    "gpa": "Điểm trung bình chung học tập",
}

_ABBR_SORTED_KEYS = sorted(HUCE_ABBREVIATIONS.keys(), key=len, reverse=True)
_ABBR_MATCH_RE = re.compile(
    r"(?<![A-Za-zÀ-ỹĐđ0-9])("
    + "|".join(re.escape(k) for k in _ABBR_SORTED_KEYS)
    + r")(?![A-Za-zÀ-ỹĐđ0-9])",
    re.IGNORECASE,
)


def normalize_query(query: str) -> str:
    """Normalize user query: Unicode NFC, strip zero-width/control chars, collapse whitespace."""
    if not query:
        return ""
    cleaned = unicodedata.normalize("NFC", query)
    cleaned = re.sub(r"[\u200b-\u200d\ufeff\u00ad]", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def expand_abbreviations_for_embedding(query: str) -> str:
    """Append canonical expansions inline after HUCE abbreviations to improve dense vector recall."""
    if not query or not query.strip():
        return query
    lowered = query.lower()
    seen: set[str] = set()

    def _replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        key = raw.lower()
        expansion = HUCE_ABBREVIATIONS.get(key)
        if not expansion or key in seen or expansion.lower() in lowered:
            return raw
        seen.add(key)
        return f"{raw} ({expansion})"

    return _ABBR_MATCH_RE.sub(_replace, query)


def get_abbreviation_expansions(query: str) -> tuple[list[str], list[str]]:
    """Return (extra_fts_tokens, extra_exact_phrases) expanding HUCE acronyms <-> full phrases."""
    if not query or not query.strip():
        return [], []
    lowered = query.lower()
    extra_tokens: list[str] = []
    extra_phrases: list[str] = []
    seen_tokens: set[str] = set()
    seen_phrases: set[str] = set()

    def _add_tokens(text: str) -> None:
        for tok in re.findall(r"[a-z0-9à-ỹ]+", text.lower()):
            if len(tok) >= 2 and tok not in seen_tokens:
                seen_tokens.add(tok)
                extra_tokens.append(tok)

    def _add_phrase(phrase: str) -> None:
        p = phrase.strip().lower()
        if p and p not in seen_phrases:
            seen_phrases.add(p)
            extra_phrases.append(p)

    # 1. Forward: acronym in query -> add full phrase & its tokens
    for m in _ABBR_MATCH_RE.finditer(lowered):
        key = m.group(1).lower()
        expansion = HUCE_ABBREVIATIONS.get(key)
        if expansion and expansion.lower() not in lowered:
            _add_tokens(expansion)
            _add_phrase(expansion)

    # 2. Reverse: full phrase in query -> add unambiguous acronym tokens (exact phrase only if len >= 3)
    for key, expansion in HUCE_ABBREVIATIONS.items():
        exp_low = expansion.lower()
        if exp_low in lowered and key not in lowered:
            _add_tokens(key)
            if len(key) >= 3 and "&" not in key and "-" not in key:
                _add_phrase(key)

    return extra_tokens[:16], extra_phrases[:4]
