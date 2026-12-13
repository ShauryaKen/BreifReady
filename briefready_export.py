"""
briefready_export.py — turn the (user-editable) Markdown Statement of Work / brief into
a downloadable DOCX or PDF. No Streamlit import, so it is unit-testable.

Supported Markdown subset (everything BriefReady generates):
  # / ## / ### headings, > quotes, - bullets (nested by 2 spaces), 1. numbered lists,
  | tables |, --- rules, **bold**, *italic*, `code`, plain paragraphs.

Because the export renders whatever is in the editable text box, the file the client gets
is exactly what the freelancer reviewed.
"""

import re
from io import BytesIO
from pathlib import Path

# ---------------------------------------------------------------------------
# Markdown -> block list
# ---------------------------------------------------------------------------
_INLINE_RE = re.compile(r"(\*\*[^*]+\*\*|\*[^*\s][^*]*\*|`[^`]+`)")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def parse_inline(text: str) -> list:
    """Return [(text, style)] where style is '', 'b', 'i' or 'c'."""
    runs = []
    for part in _INLINE_RE.split(text or ""):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            runs.append((part[2:-2], "b"))
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            runs.append((part[1:-1], "c"))
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            runs.append((part[1:-1], "i"))
        else:
            runs.append((part, ""))
    return runs


def _split_row(line: str) -> list:
    cells = line.strip().strip("|").split("|")
    return [c.strip() for c in cells]


def parse_markdown(md: str) -> list:
    """Parse into blocks: (kind, payload). kinds: h1 h2 h3 quote bullet num table hr p."""
    blocks = []
    lines = (md or "").replace("\r\n", "\n").split("\n")
    i = 0
    para = []

    def flush_para():
        if para:
            blocks.append(("p", " ".join(s.strip() for s in para)))
            para.clear()

    while i < len(lines):
        raw = lines[i]
        line = raw.rstrip()
        stripped = line.strip()

        if not stripped:
            flush_para()
            i += 1
            continue

        if stripped.startswith("|") and i + 1 < len(lines) and _TABLE_SEP_RE.match(lines[i + 1]):
            flush_para()
            rows = [_split_row(stripped)]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(_split_row(lines[i]))
                i += 1
            blocks.append(("table", rows))
            continue

        m = re.match(r"^(#{1,3})\s+(.*)$", stripped)
        if m:
            flush_para()
            blocks.append((f"h{len(m.group(1))}", m.group(2).strip()))
            i += 1
            continue

        if re.match(r"^-{3,}$", stripped) or re.match(r"^\*{3,}$", stripped):
            flush_para()
            blocks.append(("hr", ""))
            i += 1
            continue

        if stripped.startswith(">"):
            flush_para()
            quote_lines = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote_lines.append(lines[i].strip().lstrip(">").strip())
                i += 1
            blocks.append(("quote", " ".join(quote_lines)))
            continue

        m = re.match(r"^(\s*)[-*•]\s+(.*)$", line)
        if m:
            flush_para()
            level = min(len(m.group(1).replace("\t", "  ")) // 2, 3)
            blocks.append(("bullet", (level, m.group(2).strip())))
            i += 1
            continue

        m = re.match(r"^(\s*)(\d+)[.)]\s+(.*)$", line)
        if m:
            flush_para()
            level = min(len(m.group(1)) // 2, 3)
            blocks.append(("num", (level, m.group(2), m.group(3).strip())))
            i += 1
            continue

        para.append(stripped)
        i += 1
    flush_para()
    return blocks


# ---------------------------------------------------------------------------
# DOCX
# ---------------------------------------------------------------------------
def markdown_to_docx_bytes(md: str, title: str = "Statement of Work") -> bytes:
    from docx import Document
    from docx.shared import Pt, RGBColor

    doc = Document()
    doc.core_properties.title = title
    doc.core_properties.author = "BriefReady"
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)

    def add_runs(paragraph, text):
        for chunk, style in parse_inline(text):
            run = paragraph.add_run(chunk)
            if style == "b":
                run.bold = True
            elif style == "i":
                run.italic = True
            elif style == "c":
                run.font.name = "Consolas"
                run.font.size = Pt(9.5)

    for kind, payload in parse_markdown(md):
        if kind in ("h1", "h2", "h3"):
            h = doc.add_heading(level={"h1": 0, "h2": 1, "h3": 2}[kind])
            add_runs(h, payload)
        elif kind == "p":
            add_runs(doc.add_paragraph(), payload)
        elif kind == "quote":
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Pt(18)
            add_runs(p, payload)
            for r in p.runs:
                r.italic = True
                r.font.color.rgb = RGBColor(0x44, 0x4B, 0x55)
        elif kind == "bullet":
            level, text = payload
            style = "List Bullet" if level == 0 else f"List Bullet {min(level + 1, 3)}"
            add_runs(doc.add_paragraph(style=style), text)
        elif kind == "num":
            level, number, text = payload
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Pt(18 + 18 * level)
            p.paragraph_format.first_line_indent = Pt(-14)
            p.add_run(f"{number}. ")
            add_runs(p, text)
        elif kind == "hr":
            doc.add_paragraph("_" * 60)
        elif kind == "table":
            rows = payload
            cols = max(len(r) for r in rows)
            table = doc.add_table(rows=len(rows), cols=cols)
            table.style = "Table Grid"
            for ri, row in enumerate(rows):
                for ci in range(cols):
                    cell = table.cell(ri, ci)
                    cell.text = ""
                    add_runs(cell.paragraphs[0], row[ci] if ci < len(row) else "")
                    if ri == 0:
                        for r in cell.paragraphs[0].runs:
                            r.bold = True
            doc.add_paragraph()
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# PDF (reportlab)
# ---------------------------------------------------------------------------
_FONT_CANDIDATES = (
    (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    ),
    (
        "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Oblique.ttf",
        "/usr/share/fonts/dejavu/DejaVuSansMono.ttf",
    ),
)

_ASCII_FALLBACK = {
    "\u20b9": "INR ", "\u2014": "-", "\u2013": "-", "\u2018": "'", "\u2019": "'",
    "\u201c": '"', "\u201d": '"', "\u2026": "...", "\u2192": "->", "\u2022": "-",
    "\u2713": "[x]", "\u2714": "[x]", "\u00a0": " ",
}


def _latin1_safe(text: str) -> str:
    for k, v in _ASCII_FALLBACK.items():
        text = text.replace(k, v)
    return text.encode("latin-1", "replace").decode("latin-1")


def _register_fonts():
    """Use DejaVu (full Unicode incl. the rupee sign) when installed, else built-in Helvetica."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    for regular, bold, italic, mono in _FONT_CANDIDATES:
        if all(Path(p).exists() for p in (regular, bold, italic, mono)):
            try:
                pdfmetrics.registerFont(TTFont("BR-Sans", regular))
                pdfmetrics.registerFont(TTFont("BR-Sans-Bold", bold))
                pdfmetrics.registerFont(TTFont("BR-Sans-Italic", italic))
                pdfmetrics.registerFont(TTFont("BR-Mono", mono))
                pdfmetrics.registerFontFamily(
                    "BR-Sans", normal="BR-Sans", bold="BR-Sans-Bold",
                    italic="BR-Sans-Italic", boldItalic="BR-Sans-Bold",
                )
                return ("BR-Sans", "BR-Sans-Bold", "BR-Mono", False)
            except Exception:
                pass
    return ("Helvetica", "Helvetica-Bold", "Courier", True)


def markdown_to_pdf_bytes(md: str, title: str = "Statement of Work") -> bytes:
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        HRFlowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
    )

    base, bold, mono, ascii_only = _register_fonts()

    def clean(t: str) -> str:
        return _latin1_safe(t) if ascii_only else t

    def inline(text: str) -> str:
        out = []
        for chunk, style in parse_inline(clean(text)):
            safe = escape(chunk)
            if style == "b":
                out.append(f"<b>{safe}</b>")
            elif style == "i":
                out.append(f"<i>{safe}</i>")
            elif style == "c":
                out.append(f'<font face="{mono}">{safe}</font>')
            else:
                out.append(safe)
        return "".join(out)

    body = ParagraphStyle("body", fontName=base, fontSize=10, leading=14, alignment=TA_LEFT, spaceAfter=4)
    styles = {
        "h1": ParagraphStyle("h1", parent=body, fontName=bold, fontSize=20, leading=24, spaceAfter=10),
        "h2": ParagraphStyle("h2", parent=body, fontName=bold, fontSize=14, leading=18, spaceBefore=10, spaceAfter=6, textColor=colors.HexColor("#1d4ed8")),
        "h3": ParagraphStyle("h3", parent=body, fontName=bold, fontSize=11.5, leading=15, spaceBefore=6, spaceAfter=3),
        "quote": ParagraphStyle("quote", parent=body, leftIndent=10, textColor=colors.HexColor("#444B55"), backColor=colors.HexColor("#F1F5F9"), borderPadding=6, spaceBefore=4, spaceAfter=8),
        "cell": ParagraphStyle("cell", parent=body, fontSize=9, leading=12, spaceAfter=0),
        "cellb": ParagraphStyle("cellb", parent=body, fontName=bold, fontSize=9, leading=12, spaceAfter=0),
    }

    story = []
    for kind, payload in parse_markdown(md):
        if kind in ("h1", "h2", "h3"):
            story.append(Paragraph(inline(payload), styles[kind]))
        elif kind == "p":
            story.append(Paragraph(inline(payload), body))
        elif kind == "quote":
            story.append(Paragraph(inline(payload), styles["quote"]))
        elif kind == "bullet":
            level, text = payload
            st = ParagraphStyle("b", parent=body, leftIndent=14 + 14 * level, bulletIndent=4 + 14 * level, spaceAfter=2)
            story.append(Paragraph(inline(text), st, bulletText="\u2022" if not ascii_only else "-"))
        elif kind == "num":
            level, number, text = payload
            st = ParagraphStyle("n", parent=body, leftIndent=16 + 14 * level, bulletIndent=2 + 14 * level, spaceAfter=2)
            story.append(Paragraph(inline(text), st, bulletText=f"{number}."))
        elif kind == "hr":
            story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#CBD5E1"), spaceBefore=6, spaceAfter=8))
        elif kind == "table":
            rows = payload
            cols = max(len(r) for r in rows)
            data = []
            for ri, row in enumerate(rows):
                data.append([
                    Paragraph(inline(row[ci] if ci < len(row) else ""), styles["cellb" if ri == 0 else "cell"])
                    for ci in range(cols)
                ])
            avail = A4[0] - 40 * mm
            t = Table(data, colWidths=[avail / cols] * cols, repeatRows=1)
            t.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#94A3B8")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E2E8F0")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]))
            story.append(KeepTogether([t]) if len(rows) <= 8 else t)
            story.append(Spacer(1, 8))

    def footer(canvas, doc_):
        canvas.saveState()
        canvas.setFont(base, 8)
        canvas.setFillColor(colors.HexColor("#64748B"))
        canvas.drawString(20 * mm, 10 * mm, clean(f"{title} - generated by BriefReady"))
        canvas.drawRightString(A4[0] - 20 * mm, 10 * mm, f"Page {doc_.page}")
        canvas.restoreState()

    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
        topMargin=18 * mm, bottomMargin=18 * mm, title=clean(title), author="BriefReady",
    )
    doc.build(story or [Paragraph("(empty)", body)], onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
