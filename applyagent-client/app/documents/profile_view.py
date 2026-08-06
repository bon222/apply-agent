"""The candidate's full structured profile, rendered for the builder.

Retrieval fragments cannot produce a résumé. Choosing which of five employers to
show, which three of nine bullets under each, and in what order, is a selection
problem over the complete record — not a similarity search. Semantic retrieval
still earns its place as a *relevance hint*, but it is no longer the only thing
the builder sees.

Every bullet is emitted with a stable positional id (`exp.0.b3`). The builder
echoes that id back on the bullet it writes, and the validator uses it to prove
provenance mechanically. Because the id scheme has to agree exactly on both
sides, it is defined here once and imported everywhere else.
"""
from __future__ import annotations

import re
from collections.abc import Iterator

# section name → (id prefix, key holding that section's bullet-like list)
SECTION_SPEC: dict[str, tuple[str, str]] = {
    "experience": ("exp", "bullets"),
    "education": ("edu", "details"),
    "projects": ("prj", "bullets"),
    "activities": ("act", "bullets"),
}

# Flat sections also need addressable ids. Without them a résumé's PUBLICATIONS
# or CERTIFICATIONS entries have nothing citable to point at — a live run guessed
# "pub.0", which was reasonable and, until now, wrong.
FLAT_SECTION_SPEC: dict[str, str] = {
    "publications": "pub",
    "conferences": "conf",
    "awards": "awd",
    "certifications": "cert",
    "memberships": "mem",
    "languages": "lang",
    "coursework": "crs",
}


def _flat_text(item) -> str:
    """Render one flat-section record as a single citable line."""
    if not isinstance(item, dict):
        return str(item or "")
    if item.get("language"):
        level = item.get("proficiency")
        return f"{item['language']}" + (f" ({level})" if level else "")
    parts = [item.get("name"), item.get("organization"),
             item.get("date") or " – ".join(
                 str(item[k]) for k in ("start", "end") if item.get(k))]
    return ", ".join(str(p) for p in parts if p)


def iter_profile_bullets(profile: dict) -> Iterator[tuple[str, str]]:
    """Yield (bullet_id, text) for every citable line in the profile."""
    for section, (prefix, key) in SECTION_SPEC.items():
        for i, item in enumerate(profile.get(section) or []):
            if not isinstance(item, dict):
                continue
            for j, bullet in enumerate(item.get(key) or []):
                text = bullet.get("text") if isinstance(bullet, dict) else bullet
                if text:
                    yield f"{prefix}.{i}.b{j}", str(text)
    for section, prefix in FLAT_SECTION_SPEC.items():
        for i, item in enumerate(profile.get(section) or []):
            text = _flat_text(item)
            if text:
                yield f"{prefix}.{i}", text


def _dates(item: dict, start: str = "start", end: str = "end") -> str:
    return " – ".join(str(item[k]) for k in (start, end) if item.get(k))


_ONGOING = re.compile(r"present|current|now|ongoing|to date", re.I)


def _tense_marker(item: dict, end_key: str = "end") -> str:
    """State plainly whether a role has ended, and which tense that implies.

    The dates are already shown, but inferring tense from them is a step models
    get wrong in both directions — a live run rewrote four past-tense profile
    bullets into present tense for an internship that ended a year earlier.
    Whether a role has ended is a fact the code can determine, so it is computed
    here and stated rather than left to be worked out.
    """
    end = str(item.get(end_key) or "").strip()
    if end and _ONGOING.search(end):
        return "[CURRENT ROLE — present tense for ongoing duties, past tense for finished achievements]"
    return "[ENDED — every bullet must use PAST tense]"


_GPA = re.compile(r"\bgpa\b[^0-9]{0,8}(\d\.\d{1,2})(\s*/\s*\d\.?\d*)?", re.I)


def _filter_grade(grade: str, floor: float) -> str:
    """Drop a GPA that the ruleset forbids printing, keeping any honours.

    The rule is "omit a GPA below 3.0", and repeated live runs showed the model
    printing a 2.8 anyway once it had seen it. Withholding the number is more
    reliable than asking the model not to use it — and it cannot be leaked by a
    later repair pass either.
    """
    text = str(grade or "")
    match = _GPA.search(text)
    if not match:
        return text
    try:
        value = float(match.group(1))
    except ValueError:
        return text
    if value >= floor:
        return text
    remainder = (text[:match.start()] + text[match.end():]).strip(" ,;|-")
    note = f"(GPA withheld — below the {floor:g} threshold, must not appear)"
    return f"{remainder} {note}".strip() if remainder else note


def render_profile_evidence(profile: dict, relevance: list[str] | None = None,
                            gpa_floor: float = 3.0) -> str:
    """The complete profile as labelled text, plus optional relevance hints.

    `relevance` carries the terms that drove the fit score. They are passed as a
    prioritisation hint, never as a filter — the builder still sees everything
    and decides what to use.
    """
    if not profile:
        return "(profile unavailable)"
    out: list[str] = []

    personal = profile.get("personal") or {}
    out.append("=== PERSONAL ===")
    for key, label in (("name", "Full name"), ("email", "Email"), ("phone", "Phone"),
                       ("location", "Location"), ("address", "Street address"),
                       ("linkedin", "LinkedIn"), ("github", "GitHub"),
                       ("website", "Website")):
        if personal.get(key):
            out.append(f"{label}: {personal[key]}")
    if personal.get("years_experience") is not None:
        out.append(f"Years of experience: {personal['years_experience']}")
    if personal.get("summary"):
        out.append(f"Professional summary: {personal['summary']}")
    for interest in personal.get("interests") or []:
        out.append(f"Interest: {interest}")

    if profile.get("skills"):
        out.append("\n=== SKILLS (master list — select what the posting needs) ===")
        out += [f"- {s}" for s in profile["skills"]]

    if profile.get("experience"):
        out.append("\n=== EXPERIENCE ===")
        for i, e in enumerate(profile["experience"]):
            head = f"[exp.{i}] {e.get('title', '')} — {e.get('company', '')}"
            meta = [x for x in (e.get("location"), _dates(e), e.get("category")) if x]
            out.append(f"{head} | {' | '.join(meta)}" if meta else head)
            out.append(f"  {_tense_marker(e)}")
            if e.get("descriptor"):
                out.append(f"  descriptor: {e['descriptor']}")
            for j, b in enumerate(e.get("bullets") or []):
                out.append(f"  [exp.{i}.b{j}] {b}")

    if profile.get("education"):
        out.append("\n=== EDUCATION ===")
        for i, e in enumerate(profile["education"]):
            parts = [e.get("degree", ""), e.get("field", "")]
            head = f"[edu.{i}] {' in '.join(p for p in parts if p)} — {e.get('institution', '')}"
            meta = [x for x in (e.get("school"), _dates(e),
                                _filter_grade(e.get("grade"), gpa_floor)) if x]
            out.append(f"{head} | {' | '.join(meta)}" if meta else head)
            if e.get("study_abroad"):
                out.append(f"  study abroad: {e['study_abroad']}")
            for j, d in enumerate(e.get("details") or []):
                out.append(f"  [edu.{i}.b{j}] {d}")

    if profile.get("projects"):
        out.append("\n=== PROJECTS ===")
        for i, p in enumerate(profile["projects"]):
            head = f"[prj.{i}] {p.get('name', '')}"
            meta = [x for x in (p.get("dates"), ", ".join(p.get("tech") or [])) if x]
            out.append(f"{head} | {' | '.join(meta)}" if meta else head)
            out.append(f"  {_tense_marker(p, 'dates')}")
            for j, b in enumerate(p.get("bullets") or []):
                out.append(f"  [prj.{i}.b{j}] {b}")

    if profile.get("activities"):
        out.append("\n=== ACTIVITIES / LEADERSHIP ===")
        for i, a in enumerate(profile["activities"]):
            head = f"[act.{i}] {a.get('title', '')} — {a.get('organization', '')}"
            meta = [x for x in (a.get("location"), _dates(a)) if x]
            out.append(f"{head} | {' | '.join(meta)}" if meta else head)
            out.append(f"  {_tense_marker(a)}")
            for j, b in enumerate(a.get("bullets") or []):
                out.append(f"  [act.{i}.b{j}] {b}")

    for section, label in (("awards", "AWARDS & HONORS"),
                           ("certifications", "CERTIFICATIONS"),
                           ("memberships", "PROFESSIONAL MEMBERSHIPS"),
                           ("languages", "LANGUAGES"),
                           ("publications", "PUBLICATIONS"),
                           ("conferences", "CONFERENCES / PRESENTATIONS"),
                           ("coursework", "COURSEWORK")):
        items = profile.get(section) or []
        if not items:
            continue
        prefix = FLAT_SECTION_SPEC[section]
        out.append(f"\n=== {label} ===")
        if section in ("publications", "conferences"):
            out.append("Reproduce these citations VERBATIM as `oneline` entries. "
                       "Do not paraphrase them into accomplishment bullets.")
        for i, item in enumerate(items):
            out.append(f"[{prefix}.{i}] {_flat_text(item)}")

    if relevance:
        out.append("\n=== RELEVANCE HINTS ===")
        out.append("These posting requirements drove the fit score. Prioritise the "
                   "profile material that evidences them — but you still choose from "
                   "the full record above:")
        out += [f"- {term}" for term in relevance]

    return "\n".join(out)
