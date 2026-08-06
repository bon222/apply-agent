"""ResumeSpec → Markdown (screen preview) and plain text (ATS + scoring).

Three artifacts come from one spec: the .docx an employer receives, the Markdown
the dashboard shows, and the plain text the ATS scorer measures. They are all
derived from the same content, so the preview can never drift from the file the
candidate actually sends.

`estimate_lines` is the page-fit budget. python-docx cannot paginate, so page
fit is computed rather than measured: each rendered paragraph is converted to
the number of visual lines it will occupy after wrapping at the usable width,
and compared against the style's lines-per-page. It is an estimate, so it is
deliberately conservative — it is used to decide whether to ask for a trim, not
to make a legal guarantee about pagination.
"""
from __future__ import annotations

import math
import re

from .schema import CoverLetterSpec, ResumeSpec
from .style import StyleSpec, get_style


def _strip_markup(text: str) -> str:
    return re.sub(r"\*{1,2}([^*]+)\*{1,2}", r"\1", text or "")


def resume_to_markdown(spec: ResumeSpec) -> str:
    out: list[str] = [f"# {spec.name}"]
    if spec.contact_lines:
        out.append("")
        out.append("  \n".join(spec.contact_lines))
    for section in spec.sections:
        out.append("")
        out.append(f"## {section.name}")
        if section.kind in ("labeled", "paragraph"):
            out.append("")
            out.extend(section.lines)
            continue
        for entry in section.entries:
            out.append("")
            if section.kind == "oneline":
                line = entry.org
                if entry.right:
                    line = f"{line} — {entry.right}"
                out.append(line)
                continue
            head = f"**{entry.org}**" if entry.org else ""
            if entry.right:
                head = f"{head} — {entry.right}" if head else entry.right
            if head:
                out.append(head)
            if entry.descriptor:
                out.append(f"*{entry.descriptor}*")
            if entry.secondary or entry.secondary_right:
                line = entry.secondary
                if entry.secondary_right:
                    line = f"{line} — {entry.secondary_right}" if line else entry.secondary_right
                out.append(line)
            out.extend(entry.detail_lines)
            for bullet in entry.bullets:
                out.append(f"- {bullet.text}")
            for role in entry.roles:
                line = f"*{role.title}*" if role.title else ""
                if role.dates:
                    line = f"{line} — {role.dates}" if line else role.dates
                if line:
                    out.append("")
                    out.append(line)
                for bullet in role.bullets:
                    out.append(f"- {bullet.text}")
    if spec.coverage_notes:
        out.append("")
        out.append("## COVERAGE NOTES")
        out.append("")
        out.extend(f"- {note}" for note in spec.coverage_notes)
    return "\n".join(out).strip() + "\n"


def resume_to_text(spec: ResumeSpec) -> str:
    """Plain text for ATS paste fields and keyword scoring — no markup at all."""
    lines: list[str] = [spec.name]
    lines.extend(spec.contact_lines)
    for section in spec.sections:
        lines.append("")
        lines.append(section.name)
        if section.kind in ("labeled", "paragraph"):
            lines.extend(_strip_markup(line) for line in section.lines)
            continue
        for entry in section.entries:
            parts = [entry.org, entry.right]
            lines.append(_strip_markup("  ".join(p for p in parts if p)))
            if entry.descriptor:
                lines.append(_strip_markup(entry.descriptor))
            sec = [entry.secondary, entry.secondary_right]
            if any(sec):
                lines.append(_strip_markup("  ".join(p for p in sec if p)))
            lines.extend(_strip_markup(line) for line in entry.detail_lines)
            for bullet in entry.bullets:
                lines.append(_strip_markup(bullet.text))
            for role in entry.roles:
                role_line = "  ".join(p for p in (role.title, role.dates) if p)
                if role_line:
                    lines.append(_strip_markup(role_line))
                for bullet in role.bullets:
                    lines.append(_strip_markup(bullet.text))
    return "\n".join(lines).strip() + "\n"


def cover_letter_to_markdown(spec: CoverLetterSpec) -> str:
    out: list[str] = []
    if spec.format == "block":
        out.extend(spec.sender_lines)
        if spec.date:
            out.extend(["", spec.date])
        if spec.recipient_lines:
            out.append("")
            out.extend(spec.recipient_lines)
        out.append("")
    out.append(spec.salutation)
    for paragraph in spec.paragraphs:
        out.extend(["", paragraph])
    out.extend(["", spec.closing])
    if spec.signature:
        out.extend(["", spec.signature])
    return "\n".join(out).strip() + "\n"


def cover_letter_to_text(spec: CoverLetterSpec) -> str:
    return _strip_markup(cover_letter_to_markdown(spec))


def _wrapped(text: str, width: int) -> int:
    """Visual line count for one rendered paragraph."""
    clean = _strip_markup(text or "").strip()
    if not clean:
        return 1
    return max(1, math.ceil(len(clean) / max(1, width)))


def estimate_lines(spec: ResumeSpec, style: StyleSpec | None = None) -> int:
    """Rendered visual line count, mirroring docx_renderer's paragraph sequence.

    Kept structurally parallel to `build_resume_document` on purpose: if a
    paragraph is added there it must be counted here, or the page budget drifts.
    """
    style = style or get_style()
    width = style.chars_per_line()
    # The name renders larger than body text, so it costs proportionally more.
    total = math.ceil(style.name_pt / style.body_pt)
    total += len(spec.contact_lines)
    for section in spec.sections:
        total += 1                                  # blank separator
        total += math.ceil(style.header_pt / style.body_pt)
        if section.kind in ("labeled", "paragraph"):
            total += sum(_wrapped(line, width) for line in section.lines)
            continue
        for index, entry in enumerate(section.entries):
            if index:
                total += 1
            if section.kind == "oneline":
                total += _wrapped(f"{entry.org} {entry.right}", width)
                continue
            if entry.org or entry.right:
                total += _wrapped(f"{entry.org} {entry.right}", width)
            if entry.descriptor:
                total += _wrapped(entry.descriptor, width)
            if entry.secondary or entry.secondary_right:
                total += _wrapped(f"{entry.secondary} {entry.secondary_right}", width)
            total += sum(_wrapped(line, width) for line in entry.detail_lines)
            total += sum(_wrapped(f"• {b.text}", width) for b in entry.bullets)
            for role_index, role in enumerate(entry.roles):
                if role_index:
                    total += 1
                if role.title or role.dates:
                    total += _wrapped(f"{role.title} {role.dates}", width)
                total += sum(_wrapped(f"• {b.text}", width) for b in role.bullets)
    return total


def page_fit(spec: ResumeSpec, style: StyleSpec | None = None) -> dict:
    """Estimated page occupancy and how many lines are over budget."""
    style = style or get_style()
    used = estimate_lines(spec, style)
    budget = style.lines_per_page() * max(1, style.max_pages)
    return {
        "estimated_lines": used,
        "line_budget": budget,
        "estimated_pages": round(used / max(1, style.lines_per_page()), 2),
        "fits": used <= budget,
        "overflow_lines": max(0, used - budget),
    }
