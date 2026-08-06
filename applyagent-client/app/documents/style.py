"""Typography presets for rendered application documents.

Every number here was recovered from the three reference .docx templates by
reading their raw OOXML, so the rendered output is dimensionally identical to
the samples rather than an approximation of them:

    margins 0.5" all round  → usable width 7.5"
    a single RIGHT tab stop at the usable width is what produces the
    "Organization .................... City, State" alignment
    section headers carry a real paragraph bottom border (w:pBdr/w:bottom),
    never typed underscores
    single line spacing, space-after 0pt, one empty body-size line between blocks

Two presets ship. `modern` is the default (city/state only, 16pt name). The
`yu_careerlink` preset matches the stricter university submission standard
(20pt name, street address required). Sources disagreed on these specific
values; rather than hard-code one answer the disagreement is expressed here.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace


@dataclass(frozen=True)
class StyleSpec:
    name: str = "modern"

    # page geometry (inches)
    page_width: float = 8.5
    page_height: float = 11.0
    margin: float = 0.5

    # typography (points)
    font: str = "Calibri"
    name_pt: float = 16.0
    header_pt: float = 12.0
    body_pt: float = 11.0

    # behaviour
    include_street_address: bool = False
    gpa_floor: float = 3.0
    max_pages: int = 1

    # bullets
    bullet_glyph: str = "•"
    bullet_indent: float = 0.25      # glyph position
    bullet_hanging: float = 0.06     # text offset beyond the glyph → 0.31" text edge

    # separators
    contact_separator: str = " | "

    @property
    def usable_width(self) -> float:
        """Right tab stop position. Must always equal the printable width or the
        right-aligned locations and dates drift out of alignment."""
        return round(self.page_width - (2 * self.margin), 4)

    def lines_per_page(self) -> int:
        """Rendered body lines that fit on one page at this size.

        Used as the page-fit budget. python-docx cannot paginate, so this is a
        deliberate estimate: printable height / (body point size * 1.15 leading),
        minus a one-line safety margin so a borderline document does not silently
        become two pages.
        """
        printable = (self.page_height - (2 * self.margin)) * 72.0
        return max(1, int(printable / (self.body_pt * 1.15)) - 1)

    def chars_per_line(self) -> int:
        """Characters that fit across the usable width at the body size.

        Calibri averages ~0.48em per character at typical prose frequencies;
        that constant is what turns a bullet's character count into the number
        of visual lines it will occupy after wrapping.
        """
        return max(20, int((self.usable_width * 72.0) / (self.body_pt * 0.48)))


MODERN = StyleSpec()

YU_CAREERLINK = replace(
    MODERN,
    name="yu_careerlink",
    name_pt=20.0,
    include_street_address=True,
)

PRESETS: dict[str, StyleSpec] = {
    "modern": MODERN,
    "yu_careerlink": YU_CAREERLINK,
}


def get_style(preset: str = "modern", **overrides) -> StyleSpec:
    """Resolve a preset name, then apply explicit config overrides on top.

    Unknown preset names fall back to `modern` rather than raising: a typo in a
    .env file should not take down document generation.
    """
    base = PRESETS.get((preset or "modern").strip().lower(), MODERN)
    clean = {k: v for k, v in overrides.items() if v is not None}
    return replace(base, **clean) if clean else base
