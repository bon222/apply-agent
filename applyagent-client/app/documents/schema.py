"""The structured contract between the LLM and the renderers.

The model no longer writes a *document*; it emits a `ResumeSpec` describing
content only. All typography — fonts, sizes, tab alignment, borders, spacing —
belongs to the renderer. That split is the whole point: the single most cited
rejection cause in the source guides is formatting inconsistency, and content
that cannot express formatting cannot be formatted inconsistently.

Every bullet carries `source_id`, the id of the profile bullet it was rewritten
from. That is what lets the validator prove provenance mechanically instead of
asking a second model whether anything looks invented.

Parsing is deliberately forgiving about *shape* (missing keys, nulls, a string
where a list belongs) and strict about *structure* (unknown section kinds, a
spec with no sections). A model that returns slightly malformed JSON should be
repaired, not crash the pipeline.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

# Section kinds the renderers know how to lay out. Anything else is rejected at
# parse time so a hallucinated kind surfaces as a repairable error, not as a
# silently dropped section.
SECTION_KINDS = ("experience", "education", "projects", "oneline", "labeled", "paragraph")

DOCUMENT_TYPES = ("resume", "cv")


def _text(value, limit: int = 2000) -> str:
    """Collapse any scalar to clean single-spaced text."""
    if value is None:
        return ""
    return re.sub(r"[ \t]+", " ", str(value)).strip()[:limit]


def _str_list(value, limit: int = 40) -> list[str]:
    """Accept a list, or a lone string, or None — always return a clean list."""
    if value is None:
        return []
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        return []
    out = [_text(v) for v in items]
    return [v for v in out if v][:limit]


@dataclass
class Bullet:
    text: str = ""
    source_id: str = ""

    @classmethod
    def parse(cls, raw) -> "Bullet":
        if isinstance(raw, str):
            return cls(text=_text(raw))
        if not isinstance(raw, dict):
            return cls()
        return cls(
            text=_text(raw.get("text")),
            source_id=_text(raw.get("source_id") or raw.get("source_bullet_id"), 80),
        )


@dataclass
class Role:
    """One italic title/dates line plus its bullets.

    Multiple roles under a single Entry render as stacked title lines beneath one
    organization heading — the layout the reference templates use when someone
    was promoted within the same employer.
    """
    title: str = ""
    dates: str = ""
    bullets: list[Bullet] = field(default_factory=list)

    @classmethod
    def parse(cls, raw) -> "Role":
        if not isinstance(raw, dict):
            return cls()
        return cls(
            title=_text(raw.get("title"), 160),
            dates=_text(raw.get("dates"), 80),
            bullets=[b for b in (Bullet.parse(x) for x in raw.get("bullets") or []) if b.text],
        )


@dataclass
class Entry:
    """One block within a section.

    `org` is the bold left-hand anchor (organization, institution, project name,
    or — for `oneline` kinds — the entire left-hand text). `right` is whatever
    sits at the right tab stop on that same line, normally a location.
    """
    org: str = ""
    right: str = ""
    descriptor: str = ""
    secondary: str = ""            # education degree line (left)
    secondary_right: str = ""      # education date (right)
    detail_lines: list[str] = field(default_factory=list)
    roles: list[Role] = field(default_factory=list)
    bullets: list[Bullet] = field(default_factory=list)

    @classmethod
    def parse(cls, raw) -> "Entry":
        if isinstance(raw, str):
            return cls(org=_text(raw))
        if not isinstance(raw, dict):
            return cls()
        return cls(
            org=_text(raw.get("org") or raw.get("name") or raw.get("institution"), 200),
            right=_text(raw.get("right") or raw.get("location") or raw.get("dates"), 120),
            descriptor=_text(raw.get("descriptor"), 240),
            secondary=_text(raw.get("secondary") or raw.get("degree"), 200),
            secondary_right=_text(raw.get("secondary_right") or raw.get("date"), 120),
            detail_lines=_str_list(raw.get("detail_lines") or raw.get("lines")),
            roles=[r for r in (Role.parse(x) for x in raw.get("roles") or []) if r.title or r.bullets],
            bullets=[b for b in (Bullet.parse(x) for x in raw.get("bullets") or []) if b.text],
        )

    def all_bullets(self) -> list[Bullet]:
        out = list(self.bullets)
        for role in self.roles:
            out.extend(role.bullets)
        return out

    def has_content(self) -> bool:
        """An entry with nothing but whitespace would render as blank lines."""
        return bool(self.org or self.secondary or self.detail_lines
                    or self.bullets or self.roles)


@dataclass
class Section:
    name: str = ""
    kind: str = "experience"
    entries: list[Entry] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)

    @classmethod
    def parse(cls, raw) -> "Section":
        if not isinstance(raw, dict):
            raise ValueError("each section must be an object")
        kind = _text(raw.get("kind"), 40).lower() or "experience"
        if kind not in SECTION_KINDS:
            raise ValueError(
                f"unknown section kind {kind!r}; valid kinds: {', '.join(SECTION_KINDS)}")
        entries = [Entry.parse(x) for x in raw.get("entries") or []]
        return cls(
            name=_text(raw.get("name"), 80).upper(),
            kind=kind,
            entries=[e for e in entries if e.has_content()],
            lines=_str_list(raw.get("lines")),
        )

    def all_bullets(self) -> list[Bullet]:
        out: list[Bullet] = []
        for entry in self.entries:
            out.extend(entry.all_bullets())
        return out


@dataclass
class ResumeSpec:
    document_type: str = "resume"
    name: str = ""
    contact_lines: list[str] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    coverage_notes: list[str] = field(default_factory=list)

    @classmethod
    def parse(cls, raw) -> "ResumeSpec":
        if not isinstance(raw, dict):
            raise ValueError("resume spec must be a JSON object")
        doc_type = _text(raw.get("document_type"), 20).lower() or "resume"
        if doc_type not in DOCUMENT_TYPES:
            doc_type = "resume"
        name = _text(raw.get("name") or (raw.get("header") or {}).get("name"), 120)
        contact = _str_list(
            raw.get("contact_lines") or (raw.get("header") or {}).get("lines"), 6)
        sections = [Section.parse(s) for s in raw.get("sections") or []]
        # A section with no entries and no lines renders as a bare header with a
        # rule and nothing beneath it — visibly broken. Models emit these when
        # they plan a section and then find nothing to put in it, so drop them
        # here rather than asking the model to be perfect about it.
        sections = [s for s in sections if s.entries or s.lines]
        if not name:
            raise ValueError("resume spec is missing the candidate name")
        if not sections:
            raise ValueError("resume spec contains no sections")
        return cls(
            document_type=doc_type,
            name=name,
            contact_lines=contact,
            sections=sections,
            coverage_notes=_str_list(raw.get("coverage_notes"), 20),
        )

    def all_bullets(self) -> list[Bullet]:
        out: list[Bullet] = []
        for section in self.sections:
            out.extend(section.all_bullets())
        return out

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class CoverLetterSpec:
    """Block or email letter.

    The previous pipeline produced three body paragraphs and nothing else — no
    letterhead, date, recipient block, salutation, or signature. The source
    guide treats those as required parts of the document, so they are modelled
    explicitly here and the `email` format drops exactly the ones that format
    omits.
    """
    format: str = "block"          # block | email
    sender_lines: list[str] = field(default_factory=list)
    date: str = ""
    recipient_lines: list[str] = field(default_factory=list)
    salutation: str = ""
    paragraphs: list[str] = field(default_factory=list)
    closing: str = "Sincerely,"
    signature: str = ""

    @classmethod
    def parse(cls, raw) -> "CoverLetterSpec":
        if not isinstance(raw, dict):
            raise ValueError("cover letter spec must be a JSON object")
        fmt = _text(raw.get("format"), 16).lower()
        if fmt not in ("block", "email"):
            fmt = "block"
        paragraphs = [_text(p, 3000) for p in _str_list(raw.get("paragraphs"), 6)]
        paragraphs = [p for p in paragraphs if p]
        if not paragraphs:
            raise ValueError("cover letter spec has no paragraphs")
        return cls(
            format=fmt,
            sender_lines=_str_list(raw.get("sender_lines"), 6),
            date=_text(raw.get("date"), 60),
            recipient_lines=_str_list(raw.get("recipient_lines"), 6),
            salutation=_text(raw.get("salutation"), 160) or "Dear Hiring Manager,",
            paragraphs=paragraphs,
            closing=_text(raw.get("closing"), 40) or "Sincerely,",
            signature=_text(raw.get("signature"), 120),
        )

    def word_count(self) -> int:
        return sum(len(p.split()) for p in self.paragraphs)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ApplicationSpec:
    """What one LLM call produces: both documents plus coverage notes."""
    resume: ResumeSpec
    cover_letter: CoverLetterSpec

    @classmethod
    def parse(cls, raw) -> "ApplicationSpec":
        if not isinstance(raw, dict):
            raise ValueError("application spec must be a JSON object")
        if "resume" not in raw:
            raise ValueError("application spec is missing the 'resume' object")
        if "cover_letter" not in raw:
            raise ValueError("application spec is missing the 'cover_letter' object")
        return cls(
            resume=ResumeSpec.parse(raw["resume"]),
            cover_letter=CoverLetterSpec.parse(raw["cover_letter"]),
        )

    def to_dict(self) -> dict:
        return {"resume": self.resume.to_dict(), "cover_letter": self.cover_letter.to_dict()}


def extract_json(text: str) -> dict:
    """Pull the JSON object out of a model response.

    Handles the three things models actually do: return clean JSON, wrap it in a
    ```json fence, or bracket it with a sentence of commentary. Falls back to a
    brace-matching scan so a trailing "Hope this helps!" cannot break parsing.
    """
    raw = (text or "").strip()
    if not raw:
        raise ValueError("model returned an empty response")

    fence = re.search(r"```(?:json)?\s*(.+?)```", raw, re.DOTALL)
    if fence:
        raw = fence.group(1).strip()

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    start = raw.find("{")
    if start < 0:
        raise ValueError("model response contained no JSON object")
    depth, in_string, escaped = 0, False, False
    for i in range(start, len(raw)):
        ch = raw[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return json.loads(raw[start:i + 1])
    raise ValueError("model response contained an unterminated JSON object")


def parse_application(text: str) -> ApplicationSpec:
    """Model response → validated ApplicationSpec."""
    return ApplicationSpec.parse(extract_json(text))
