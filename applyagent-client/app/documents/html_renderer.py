"""ResumeSpec / CoverLetterSpec → page-accurate HTML.

A third renderer, deliberately parallel to `docx_renderer`. The Markdown preview
is fine for reading text, but it discards exactly the things that make the
document look right — the right-aligned location and date columns, the ruled
section headers, the real point sizes — so what the candidate reviewed on screen
never resembled the file an employer received.

Every dimension here comes from the same `StyleSpec` the .docx renderer uses, so
the two cannot drift. The CSS mirrors the Word layout mechanics:

    the right tab stop      → a flex row with `justify-content: space-between`
    w:pBdr/w:bottom         → `border-bottom` on the section header
    0.5" margins on Letter  → a fixed 8.5×11in page box with matching padding

`@page` + a print stylesheet mean the browser's own Print-to-PDF produces the
same geometry, so the PDF path and the .docx path finally agree.

Content is escaped first and inline `**bold**` / `*italic*` applied afterwards,
so model-authored text can never inject markup.
"""
from __future__ import annotations

import html
import re

from .schema import CoverLetterSpec, ResumeSpec
from .style import StyleSpec, get_style

_MARKUP = re.compile(r"(\*\*.+?\*\*|\*[^*]+?\*)")


def _inline(text: str) -> str:
    """Escape, then convert the tiny emphasis markup into real tags."""
    out = []
    for chunk in _MARKUP.split(text or ""):
        if not chunk:
            continue
        if chunk.startswith("**") and chunk.endswith("**") and len(chunk) > 4:
            out.append(f"<strong>{html.escape(chunk[2:-2])}</strong>")
        elif chunk.startswith("*") and chunk.endswith("*") and len(chunk) > 2:
            out.append(f"<em>{html.escape(chunk[1:-1])}</em>")
        else:
            out.append(html.escape(chunk))
    return "".join(out)


def _row(left: str, right: str, *, bold: bool = False, italic: bool = False) -> str:
    """The core template line: left text, right text pinned to the margin."""
    classes = " ".join(c for c in ("row", "b" if bold else "", "i" if italic else "") if c)
    right_html = f'<span class="right">{_inline(right)}</span>' if right else ""
    return f'<div class="{classes}"><span class="left">{_inline(left)}</span>{right_html}</div>'


def _entry_html(entry, kind: str) -> str:
    if kind == "oneline":
        return _row(entry.org, entry.right)

    parts: list[str] = []
    if entry.org or entry.right:
        parts.append(_row(entry.org, entry.right, bold=True))
    if entry.descriptor:
        parts.append(f'<div class="row i"><span class="left">'
                     f'{_inline(entry.descriptor)}</span></div>')
    if entry.secondary or entry.secondary_right:
        parts.append(_row(entry.secondary, entry.secondary_right))
    for line in entry.detail_lines:
        parts.append(f'<div class="line">{_inline(line)}</div>')
    if entry.bullets:
        parts.append("<ul>" + "".join(
            f"<li>{_inline(b.text)}</li>" for b in entry.bullets) + "</ul>")
    for index, role in enumerate(entry.roles):
        if index:
            parts.append('<div class="gap"></div>')
        if role.title or role.dates:
            parts.append(_row(role.title, role.dates, italic=True))
        if role.bullets:
            parts.append("<ul>" + "".join(
                f"<li>{_inline(b.text)}</li>" for b in role.bullets) + "</ul>")
    return "".join(parts)


def resume_to_html(spec: ResumeSpec, style: StyleSpec | None = None) -> str:
    """The résumé as a single page-shaped block (no <html> wrapper)."""
    style = style or get_style()
    parts = [f'<div class="doc-page">',
             f'<div class="name">{html.escape(spec.name.upper())}</div>']
    for line in spec.contact_lines:
        parts.append(f'<div class="contact">{_inline(line)}</div>')

    for section in spec.sections:
        parts.append(f'<div class="section-head">{html.escape(section.name)}</div>')
        if section.kind in ("labeled", "paragraph"):
            for line in section.lines:
                parts.append(f'<div class="line">{_inline(line)}</div>')
            continue
        for index, entry in enumerate(section.entries):
            if index:
                parts.append('<div class="gap"></div>')
            parts.append(_entry_html(entry, section.kind))
    parts.append("</div>")
    return "".join(parts)


def cover_letter_to_html(spec: CoverLetterSpec, style: StyleSpec | None = None) -> str:
    style = style or get_style()
    parts = ['<div class="doc-page letter">']
    if spec.format == "block":
        for line in spec.sender_lines:
            parts.append(f'<div class="line">{_inline(line)}</div>')
        if spec.date:
            parts.append(f'<div class="gap"></div><div class="line">{_inline(spec.date)}</div>')
        if spec.recipient_lines:
            parts.append('<div class="gap"></div>')
            for line in spec.recipient_lines:
                parts.append(f'<div class="line">{_inline(line)}</div>')
        parts.append('<div class="gap"></div>')
    parts.append(f'<div class="line">{_inline(spec.salutation)}</div>')
    for paragraph in spec.paragraphs:
        parts.append(f'<p>{_inline(paragraph)}</p>')
    parts.append(f'<div class="line">{_inline(spec.closing)}</div>')
    if spec.signature:
        parts.append('<div class="gap"></div>'
                     f'<div class="line">{_inline(spec.signature)}</div>')
    parts.append("</div>")
    return "".join(parts)


def document_css(style: StyleSpec | None = None, *, screen: bool = True) -> str:
    """CSS derived from the StyleSpec, so preview and .docx cannot disagree."""
    style = style or get_style()
    bullet_text = style.bullet_indent + style.bullet_hanging
    paper = (
        "  .doc-page { background:#fff; box-shadow:0 1px 6px rgba(0,0,0,.28); margin:0 auto 18px; }"
        if screen else "  .doc-page { background:#fff; }")
    return f"""
  .doc-page {{
    width: {style.page_width}in;
    min-height: {style.page_height}in;
    padding: {style.margin}in;
    box-sizing: border-box;
    font-family: {style.font}, Candara, "Segoe UI", Optima, Arial, sans-serif;
    font-size: {style.body_pt}pt;
    line-height: 1.15;
    color: #000;
  }}
{paper}
  .doc-page .name {{
    font-size: {style.name_pt}pt; font-weight: 700; text-align: center;
    text-transform: uppercase; letter-spacing: .5px; margin: 0;
  }}
  .doc-page .contact {{ text-align: center; }}
  .doc-page .section-head {{
    font-size: {style.header_pt}pt; font-weight: 700; text-transform: uppercase;
    border-bottom: 0.75pt solid #000;      /* the w:pBdr/w:bottom equivalent */
    margin-top: {style.body_pt}pt; margin-bottom: 2pt;
  }}
  /* The single RIGHT tab stop at the usable width — what aligns every
     location and date column in the reference templates. */
  .doc-page .row {{ display: flex; justify-content: space-between; gap: 1.5em; }}
  .doc-page .row .left {{ flex: 1 1 auto; min-width: 0; }}
  .doc-page .row .right {{ flex: 0 0 auto; white-space: nowrap; text-align: right; }}
  .doc-page .row.b .left {{ font-weight: 700; }}
  .doc-page .row.i .left {{ font-style: italic; }}
  .doc-page .line {{ }}
  .doc-page .gap {{ height: {style.body_pt}pt; }}
  .doc-page ul {{ margin: 0; padding: 0; list-style: none; }}
  .doc-page ul li {{
    padding-left: {bullet_text}in;
    text-indent: -{style.bullet_hanging}in;
  }}
  .doc-page ul li::before {{ content: "{style.bullet_glyph}  "; }}
  .doc-page.letter p {{ margin: 0 0 {style.body_pt}pt; }}
  .doc-page strong {{ font-weight: 700; }}
  .doc-page em {{ font-style: italic; }}

  @media print {{
    @page {{ size: {style.page_width}in {style.page_height}in; margin: 0; }}
    body {{ margin: 0; background: #fff; }}
    .doc-page {{ box-shadow: none; margin: 0; width: auto; min-height: auto;
                 padding: {style.margin}in; }}
  }}
"""
