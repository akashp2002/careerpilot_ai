"""Builds small PDFs for tests, with control over position, color and size.

Coordinates are PDF points from the bottom-left of a 612x792 page.
"""


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


class PdfPage:
    def __init__(self):
        self.ops: list[str] = []

    def text(self, x: float, y: float, value: str, size: float = 11, color=(0, 0, 0)) -> "PdfPage":
        r, g, b = color
        self.ops.append(f"BT /F1 {size} Tf {r} {g} {b} rg {x} {y} Td ({_escape(value)}) Tj ET")
        return self

    def lines(self, x: float, top_y: float, values: list[str], size: float = 11, leading: float = 14, color=(0, 0, 0)) -> "PdfPage":
        for i, value in enumerate(values):
            self.text(x, top_y - i * leading, value, size, color)
        return self

    def latex_line(self, x: float, y: float, words: list[str], size: float = 10, gap: float = 0.28) -> "PdfPage":
        """Words placed by moving the cursor, with no space characters, as
        LaTeX does. `gap` is the space between them as a share of the font size."""
        parts = f" {-round(gap * 1000)} ".join(f"({_escape(word)})" for word in words)
        self.ops.append(f"BT /F1 {size} Tf 0 0 0 rg {x} {y} Td [{parts}] TJ ET")
        return self

    def rect(self, x: float, y: float, w: float, h: float, color=(0, 0, 0)) -> "PdfPage":
        r, g, b = color
        self.ops.append(f"{r} {g} {b} rg {x} {y} {w} {h} re f")
        return self


def build_pdf(*pages: PdfPage) -> bytes:
    objects: list[bytes] = [b"", b""]  # catalog and page tree, filled in below
    page_ids = []
    font_id = None
    for page in pages:
        stream = "\n".join(page.ops).encode("latin-1")
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        content_id = len(objects)
        if font_id is None:
            objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
            font_id = len(objects)
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
            b"/Resources << /Font << /F1 %d 0 R >> >> >>" % (content_id, font_id)
        )
        page_ids.append(len(objects))
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    kids = b" ".join(b"%d 0 R" % i for i in page_ids)
    objects[1] = b"<< /Type /Pages /Kids [" + kids + b"] /Count %d >>" % len(page_ids)

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


def build_docx(paragraphs: list[str], extra_body_xml: str = "", header: str | None = None) -> bytes:
    """A minimal .docx. `paragraphs` are plain text; `extra_body_xml` is
    appended raw inside <w:body> for runs with properties."""
    import io
    import zipfile

    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

    def para(text: str) -> str:
        return f"<w:p><w:r><w:t xml:space=\"preserve\">{text}</w:t></w:r></w:p>"

    document = f'<?xml version="1.0" encoding="UTF-8"?><w:document {ns}><w:body>' + \
        "".join(para(p) for p in paragraphs) + extra_body_xml + "</w:body></w:document>"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", document)
        if header is not None:
            archive.writestr("word/header1.xml", f'<w:hdr {ns}>{para(header)}</w:hdr>')
    return buffer.getvalue()
