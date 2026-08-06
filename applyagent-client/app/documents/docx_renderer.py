"""ResumeSpec / CoverLetterSpec → Microsoft Word (.docx).

This module owns 100% of the document's appearance. Nothing upstream of it can
influence typography, which is precisely why formatting is now consistent by
construction rather than by instruction.

The three layout mechanics recovered from the reference templates:

  right tab stop   a single RIGHT-aligned tab at the usable width. Writing
                   "Org\\tCity, State" then puts the location flush right, and
                   because every body paragraph shares the same stop, every
                   location and date column lines up exactly.
  bottom border    section headers get a real w:pBdr/w:bottom element. The
                   templates were authored by typing underscores three times;
                   a true paragraph border is what that was imitating and it
                   survives ATS text extraction cleanly.
  zero spacing     single line spacing with space-after 0pt, and one empty
                   body-size paragraph used deliberately as the block separator.

Inline emphasis inside spec strings uses a tiny **bold** / *italic* markup so
content can carry emphasis without carrying formatting decisions.
"""
from __future__ import annotations

import re
from io import BytesIO

from docx import Document
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt

from .schema import CoverLetterSpec, ResumeSpec
from .style import StyleSpec, get_style

# **bold** or *italic*; the alternation order matters so ** wins over *.
_MARKUP = re.compile(r"(\*\*.+?\*\*|\*[^*]+?\*)")


def _add_runs(paragraph, text: str, style: StyleSpec, *,
              bold: bool = False, italic: bool = False, size: float | None = None,
              caps: bool = False):
    """Append text to a paragraph, honouring inline **bold** / *italic* markup."""
    pt = Pt(size if size is not None else style.body_pt)
    for chunk in _MARKUP.split(text or ""):
        if not chunk:
            continue
        chunk_bold, chunk_italic = bold, italic
        if chunk.startswith("**") and chunk.endswith("**") and len(chunk) > 4:
            chunk, chunk_bold = chunk[2:-2], True
        elif chunk.startswith("*") and chunk.endswith("*") and len(chunk) > 2:
            chunk, chunk_italic = chunk[1:-1], True
        run = paragraph.add_run(chunk.upper() if caps else chunk)
        run.bold, run.italic = chunk_bold, chunk_italic
        run.font.size = pt
        run.font.name = style.font
        # Word ignores the ascii font alone for some ranges; set the east-asian
        # and complex-script slots too or it silently substitutes a default.
        rpr = run._element.get_or_add_rPr()
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is None:
            rfonts = OxmlElement("w:rFonts")
            rpr.append(rfonts)
        for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
            rfonts.set(qn(attr), style.font)
    return paragraph


def _new_paragraph(doc, style: StyleSpec, *, tab: bool = True, space_after: float = 0.0):
    """A body paragraph carrying the shared right tab stop and zeroed spacing."""
    p = doc.add_paragraph()
    fmt = p.paragraph_format
    fmt.space_before = Pt(0)
    fmt.space_after = Pt(space_after)
    fmt.line_spacing = 1.0
    if tab:
        fmt.tab_stops.add_tab_stop(Inches(style.usable_width), WD_TAB_ALIGNMENT.RIGHT)
    return p


def _blank(doc, style: StyleSpec):
    """The block separator: one empty paragraph at body size."""
    p = _new_paragraph(doc, style, tab=False)
    run = p.add_run("")
    run.font.size = Pt(style.body_pt)
    run.font.name = style.font
    return p


def _bottom_border(paragraph):
    """Full-width rule beneath a section header."""
    ppr = paragraph._element.get_or_add_pPr()
    borders = ppr.find(qn("w:pBdr"))
    if borders is None:
        borders = OxmlElement("w:pBdr")
        ppr.append(borders)
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")        # eighths of a point → 0.75pt
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "000000")
    borders.append(bottom)


def _left_right(doc, style: StyleSpec, left: str, right: str, *,
                bold: bool = False, italic: bool = False):
    """The core template line: left text, then right-tabbed text."""
    p = _new_paragraph(doc, style)
    _add_runs(p, left, style, bold=bold, italic=italic)
    if right:
        _add_runs(p, "\t", style)
        _add_runs(p, right, style)
    return p


def _section_header(doc, style: StyleSpec, name: str):
    p = _new_paragraph(doc, style)
    _add_runs(p, name, style, bold=True, size=style.header_pt, caps=True)
    _bottom_border(p)
    return p


def _bullet(doc, style: StyleSpec, text: str):
    p = _new_paragraph(doc, style)
    fmt = p.paragraph_format
    fmt.left_indent = Inches(style.bullet_indent + style.bullet_hanging)
    fmt.first_line_indent = Inches(-style.bullet_hanging)
    _add_runs(p, f"{style.bullet_glyph} {text}", style)
    return p


def _configure_page(doc, style: StyleSpec):
    section = doc.sections[0]
    section.page_width = Inches(style.page_width)
    section.page_height = Inches(style.page_height)
    section.left_margin = section.right_margin = Inches(style.margin)
    section.top_margin = section.bottom_margin = Inches(style.margin)
    normal = doc.styles["Normal"]
    normal.font.name = style.font
    normal.font.size = Pt(style.body_pt)
    normal.paragraph_format.space_after = Pt(0)
    normal.paragraph_format.line_spacing = 1.0


def _render_entry(doc, style: StyleSpec, entry, kind: str):
    if kind == "oneline":
        _left_right(doc, style, entry.org, entry.right)
        return

    # Organization / institution / project name — bold, location right-tabbed.
    if entry.org or entry.right:
        _left_right(doc, style, entry.org, entry.right, bold=True)
    if entry.descriptor:
        p = _new_paragraph(doc, style)
        _add_runs(p, entry.descriptor, style, italic=True)
    # Education degree line: plain left, date right.
    if entry.secondary or entry.secondary_right:
        _left_right(doc, style, entry.secondary, entry.secondary_right)
    for line in entry.detail_lines:
        p = _new_paragraph(doc, style)
        _add_runs(p, line, style)
    for bullet in entry.bullets:
        _bullet(doc, style, bullet.text)
    for index, role in enumerate(entry.roles):
        if index:
            _blank(doc, style)
        if role.title or role.dates:
            _left_right(doc, style, role.title, role.dates, italic=True)
        for bullet in role.bullets:
            _bullet(doc, style, bullet.text)


def build_resume_document(spec: ResumeSpec, style: StyleSpec | None = None) -> Document:
    style = style or get_style()
    doc = Document()
    _configure_page(doc, style)

    header = _new_paragraph(doc, style, tab=False)
    header.alignment = 1  # centered
    _add_runs(header, spec.name, style, bold=True, size=style.name_pt, caps=True)
    for line in spec.contact_lines:
        p = _new_paragraph(doc, style, tab=False)
        p.alignment = 1
        _add_runs(p, line, style)

    for section in spec.sections:
        _blank(doc, style)
        _section_header(doc, style, section.name)
        if section.kind in ("labeled", "paragraph"):
            for line in section.lines:
                p = _new_paragraph(doc, style)
                _add_runs(p, line, style)
            continue
        for index, entry in enumerate(section.entries):
            if index:
                _blank(doc, style)
            _render_entry(doc, style, entry, section.kind)
    return doc


def build_cover_letter_document(spec: CoverLetterSpec,
                                style: StyleSpec | None = None) -> Document:
    style = style or get_style()
    doc = Document()
    _configure_page(doc, style)

    if spec.format == "block":
        for line in spec.sender_lines:
            _add_runs(_new_paragraph(doc, style, tab=False), line, style)
        if spec.date:
            _blank(doc, style)
            _add_runs(_new_paragraph(doc, style, tab=False), spec.date, style)
        if spec.recipient_lines:
            _blank(doc, style)
            for line in spec.recipient_lines:
                _add_runs(_new_paragraph(doc, style, tab=False), line, style)
        _blank(doc, style)

    _add_runs(_new_paragraph(doc, style, tab=False), spec.salutation, style)
    for paragraph in spec.paragraphs:
        _blank(doc, style)
        _add_runs(_new_paragraph(doc, style, tab=False), paragraph, style)

    _blank(doc, style)
    _add_runs(_new_paragraph(doc, style, tab=False), spec.closing, style)
    if spec.format == "block":
        _blank(doc, style)   # signature space
    if spec.signature:
        _add_runs(_new_paragraph(doc, style, tab=False), spec.signature, style)
    return doc


def _to_bytes(doc) -> bytes:
    buffer = BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def render_resume_docx(spec: ResumeSpec, style: StyleSpec | None = None) -> bytes:
    return _to_bytes(build_resume_document(spec, style))


def render_cover_letter_docx(spec: CoverLetterSpec, style: StyleSpec | None = None) -> bytes:
    return _to_bytes(build_cover_letter_document(spec, style))


def document_filename(name: str, kind: str = "RESUME") -> str:
    """`FIRSTNAME LASTNAME RESUME.docx` — the naming convention the guides require."""
    clean = re.sub(r"[^A-Za-z0-9 \-']", "", name or "Candidate").strip() or "Candidate"
    return f"{clean.upper()} {kind.upper()}.docx"
