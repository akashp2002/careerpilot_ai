"""Text extraction for uploaded resumes (PDF and Word .docx).

Beyond pulling out the text, this is where three intake problems are
handled:

* Hidden text. White-on-white or microscopic text is a known way to game
  AI resume screeners (stuffing in skills, or instructions aimed at the
  model). Characters a reader can't see are left out of the text and
  reported, so they can't inflate the profile or reach the LLM.
* Two-column layouts. pdfplumber reads a page line by line across its full
  width, which interleaves a sidebar with the main column ("Python  Senior
  Engineer at Acme ..."). Pages with a clear vertical gutter are read
  column by column instead.
* Word files, read straight from the .docx XML (no extra dependency).

Everything runs in memory: uploads are never written to disk.
"""
import io
import re
import zipfile
from dataclasses import dataclass, field
from xml.etree import ElementTree

import pdfplumber
from fastapi import HTTPException

from app.core.guardrails import validate_pdf_pages

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

MIN_VISIBLE_FONT_SIZE = 2.0     # points; hidden-text tricks use ~0.1-1pt
# A gap wider than this share of the font size is a space. pdfplumber's default,
# a fixed 3 points, is wider than the spaces in a LaTeX resume (2.8 points at
# 10pt, with no space characters in the file), so whole lines became one word
WORD_GAP = 0.18
LIGHT_TEXT_LUMINANCE = 0.92     # text this light is invisible on a white page
DARK_BACKGROUND_LUMINANCE = 0.6
MAX_DOCX_XML_BYTES = 20 * 1024 * 1024


@dataclass
class ExtractedText:
    text: str
    source_format: str                      # "pdf" | "docx"
    hidden_text: str = ""                   # what was left out as invisible
    warnings: list[str] = field(default_factory=list)


def detect_format(contents: bytes) -> str:
    """The file type from its first bytes; browsers' content types vary."""
    if contents.startswith(b"%PDF-"):
        return "pdf"
    if contents.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(contents)) as archive:
                if "word/document.xml" in archive.namelist():
                    return "docx"
        except zipfile.BadZipFile:
            pass
    raise HTTPException(
        status_code=400,
        detail="Please upload your resume as a PDF or a Word (.docx) file.",
    )


# ── PDF ───────────────────────────────────────────────────────────────────────

def _luminance(color) -> float | None:
    """0 (black) to 1 (white) for pdfplumber's gray / RGB / CMYK tuples."""
    if color is None:
        return None
    if isinstance(color, (int, float)):
        color = (color,)
    try:
        values = [float(v) for v in color]
    except (TypeError, ValueError):
        return None  # pattern or named color space
    if len(values) == 1:
        return values[0]
    if len(values) == 3:
        r, g, b = values
        return 0.299 * r + 0.587 * g + 0.114 * b
    if len(values) == 4:
        c, m, y, k = values
        return (1 - k) * (1 - (0.299 * c + 0.587 * m + 0.114 * y))
    return None


def _contains(box: dict, x: float, y: float) -> bool:
    return box["x0"] <= x <= box["x1"] and box["top"] <= y <= box["bottom"]


def _visible_char_test(page):
    """A predicate for page.filter() that keeps only characters a reader can see.

    Light text counts as visible when it sits on a dark filled shape or on an
    image (white text in a colored sidebar is a common resume design).
    """
    backgrounds = [
        shape for shape in [*page.rects, *page.curves]
        if shape.get("fill") and (_luminance(shape.get("non_stroking_color")) or 1.0) < DARK_BACKGROUND_LUMINANCE
    ] + list(page.images)
    width, height = page.width, page.height

    def is_visible(obj) -> bool:
        if obj.get("object_type") != "char":
            return True
        if obj.get("size", 10) < MIN_VISIBLE_FONT_SIZE:
            return False
        cx = (obj["x0"] + obj["x1"]) / 2
        cy = (obj["top"] + obj["bottom"]) / 2
        if not (0 <= cx <= width and 0 <= cy <= height):
            return False  # drawn off the page
        lum = _luminance(obj.get("non_stroking_color"))
        if lum is not None and lum >= LIGHT_TEXT_LUMINANCE:
            return any(_contains(bg, cx, cy) for bg in backgrounds)
        return True

    return is_visible


def _column_split(words: list[dict], width: float, height: float) -> tuple[float, float] | None:
    """(gutter_x, header_bottom) if the page is laid out in two columns.

    A gutter is a vertical band in the middle of the page that (almost) no
    word crosses, with plenty of text on both sides at the same heights. A
    full-width header (name, contact line) may cross it at the top; the
    columns start below it.
    """
    if len(words) < 30:
        return None
    # Search inside the text's own width (margins are empty too).
    text_left = min(w["x0"] for w in words)
    text_right = max(w["x1"] for w in words)
    span = text_right - text_left
    xs = list(range(int(text_left + 0.15 * span), int(text_right - 0.15 * span), 2))
    if not xs:
        return None
    counts = [sum(1 for w in words if w["x0"] - 2 < x < w["x1"] + 2) for x in xs]
    fewest = min(counts)
    # Middle of the widest band of x positions crossed by the fewest words
    best_run, run = [], []
    for x, count in zip(xs, counts):
        run = run + [x] if count == fewest else []
        if len(run) > len(best_run):
            best_run = run
    gutter_x = best_run[len(best_run) // 2]
    crossing = [w for w in words if w["x0"] - 2 < gutter_x < w["x1"] + 2]

    header_bottom = max((w["bottom"] for w in crossing), default=0.0)
    if crossing and header_bottom > height * 0.3:
        return None  # text crosses the middle well down the page: one column
    body = [w for w in words if w["top"] >= header_bottom]
    left = [w for w in body if w["x1"] <= gutter_x]
    right = [w for w in body if w["x0"] >= gutter_x]
    # A sidebar can be sparse (one skill per line), so the bar is low, but a
    # column must carry a real share of the text over several lines: a
    # strip of right-aligned dates in a one-column resume does neither.
    if min(len(left), len(right)) < max(8, 0.1 * len(body)):
        return None
    chars = lambda ws: sum(len(w["text"]) for w in ws)  # noqa: E731
    if min(chars(left), chars(right)) < 0.12 * chars(body):
        return None
    rows = lambda ws: len({round(w["top"] / 3) for w in ws})  # noqa: E731
    if min(rows(left), rows(right)) < 5:
        return None

    def span(ws):
        return min(w["top"] for w in ws), max(w["bottom"] for w in ws)

    (l_top, l_bottom), (r_top, r_bottom) = span(left), span(right)
    overlap = min(l_bottom, r_bottom) - max(l_top, r_top)
    if overlap < 0.5 * min(l_bottom - l_top, r_bottom - r_top):
        return None  # one block above the other, not side by side
    return float(gutter_x), float(header_bottom)


def _page_text(page) -> tuple[str, str]:
    """(visible text in reading order, hidden text) for one PDF page."""
    is_visible = _visible_char_test(page)
    hidden = "".join(c["text"] for c in page.chars if not is_visible(c))
    visible_page = page.filter(is_visible)

    words = visible_page.extract_words(x_tolerance_ratio=WORD_GAP)
    split = _column_split(words, page.width, page.height)
    if split is None:
        return visible_page.extract_text(x_tolerance_ratio=WORD_GAP) or "", hidden

    gutter_x, header_bottom = split
    regions = [
        (0, 0, page.width, header_bottom),
        (0, header_bottom, gutter_x, page.height),
        (gutter_x, header_bottom, page.width, page.height),
    ]
    parts = []
    for bbox in regions:
        if bbox[3] - bbox[1] < 1:
            continue
        text = visible_page.within_bbox(bbox).extract_text(x_tolerance_ratio=WORD_GAP)
        if text and text.strip():
            parts.append(text.strip())
    return "\n\n".join(parts), hidden


def extract_pdf_text(contents: bytes) -> ExtractedText:
    """CPU-bound; run it in a worker thread."""
    texts, hidden_parts = [], []
    with pdfplumber.open(io.BytesIO(contents)) as pdf:
        validate_pdf_pages(len(pdf.pages))
        for page in pdf.pages:
            text, hidden = _page_text(page)
            if text:
                texts.append(text)
            if hidden.strip():
                hidden_parts.append(hidden)
    return ExtractedText(text="\n\n".join(texts), source_format="pdf", hidden_text=" ".join(hidden_parts))


def pdf_page_count(contents: bytes) -> int:
    with pdfplumber.open(io.BytesIO(contents)) as pdf:
        return len(pdf.pages)


# ── DOCX ──────────────────────────────────────────────────────────────────────

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"


def _hex_luminance(value: str | None) -> float | None:
    if not value or not re.fullmatch(r"[0-9A-Fa-f]{6}", value):
        return None
    r, g, b = (int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return 0.299 * r + 0.587 * g + 0.114 * b


def _shading_is_dark(element) -> bool:
    shading = element.find(f"{_W}shd") if element is not None else None
    lum = _hex_luminance(shading.get(f"{_W}fill")) if shading is not None else None
    return lum is not None and lum < DARK_BACKGROUND_LUMINANCE


def _run_is_hidden(run, paragraph_dark: bool) -> bool:
    props = run.find(f"{_W}rPr")
    if props is None:
        return False
    if props.find(f"{_W}vanish") is not None:
        return True
    size = props.find(f"{_W}sz")
    if size is not None:
        try:
            if int(size.get(f"{_W}val", "24")) / 2 < MIN_VISIBLE_FONT_SIZE:
                return True
        except ValueError:
            pass
    color = props.find(f"{_W}color")
    lum = _hex_luminance(color.get(f"{_W}val")) if color is not None else None
    if lum is not None and lum >= LIGHT_TEXT_LUMINANCE:
        return not (paragraph_dark or _shading_is_dark(props))
    return False


def _docx_part_text(xml_bytes: bytes) -> tuple[list[str], list[str]]:
    if b"<!DOCTYPE" in xml_bytes or b"<!ENTITY" in xml_bytes:
        raise HTTPException(status_code=400, detail="This Word file can't be read. Please upload a PDF instead.")
    root = ElementTree.fromstring(xml_bytes)
    # Text boxes are stored twice (modern shape + legacy fallback copy).
    for parent in list(root.iter()):
        for child in list(parent):
            if child.tag == _MC_FALLBACK:
                parent.remove(child)
    # Table cells with a dark fill make white text visible.
    dark_cells = {
        id(p)
        for cell in root.iter(f"{_W}tc")
        if _shading_is_dark(cell.find(f"{_W}tcPr"))
        for p in cell.iter(f"{_W}p")
    }
    lines, hidden = [], []
    for paragraph in root.iter(f"{_W}p"):
        paragraph_dark = id(paragraph) in dark_cells or _shading_is_dark(paragraph.find(f"{_W}pPr"))
        parts = []
        # Runs of paragraphs nested inside this one (text boxes) are read
        # when the loop reaches those paragraphs.
        nested = {id(r) for q in paragraph.iter(f"{_W}p") if q is not paragraph for r in q.iter(f"{_W}r")}
        for run in paragraph.iter(f"{_W}r"):
            if id(run) in nested:
                continue
            target = hidden if _run_is_hidden(run, paragraph_dark) else parts
            for node in run:
                if node.tag == f"{_W}t" and node.text:
                    target.append(node.text)
                elif node.tag == f"{_W}tab" and target is parts:
                    parts.append("\t")
                elif node.tag in (f"{_W}br", f"{_W}cr") and target is parts:
                    parts.append("\n")
        line = "".join(parts).strip()
        if line:
            lines.append(line)
    return lines, hidden


def extract_docx_text(contents: bytes) -> ExtractedText:
    """Paragraph text from the document body plus its headers (where the
    name and contact line often live), minus hidden runs."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(contents))
    except zipfile.BadZipFile:
        raise HTTPException(status_code=400, detail="This Word file looks damaged. Please upload a PDF instead.")
    with archive:
        names = archive.namelist()
        parts = sorted(n for n in names if re.fullmatch(r"word/header\d*\.xml", n)) + ["word/document.xml"]
        lines, hidden = [], []
        for name in parts:
            if archive.getinfo(name).file_size > MAX_DOCX_XML_BYTES:
                raise HTTPException(status_code=400, detail="This Word file is too large to read.")
            part_lines, part_hidden = _docx_part_text(archive.read(name))
            lines.extend(part_lines)
            hidden.extend(part_hidden)
    return ExtractedText(text="\n".join(lines), source_format="docx", hidden_text="".join(hidden))


def extract_text(contents: bytes, file_format: str) -> ExtractedText:
    """CPU-bound; run it in a worker thread."""
    if file_format == "pdf":
        return extract_pdf_text(contents)
    return extract_docx_text(contents)
