"""Model output → validated, rendered, scored application documents.

One entry point, `assemble()`, sits between the LLM and everything downstream.
It parses the structured spec, renders every artifact from it, runs the
deterministic rule checks, and measures ATS keyword coverage.

The spec itself is what gets stored, not the rendered text. Re-rendering after a
template or style change therefore costs zero LLM calls, and the .docx a
candidate downloads is always regenerated from the same content the reviewer
approved.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date

from .ats import (
    extract_keywords,
    keyword_relevance,
    score_application,
    supported_keyword_coverage,
)
from .schema import parse_application
from .style import StyleSpec, get_style
from .text_renderer import (
    cover_letter_to_markdown,
    cover_letter_to_text,
    page_fit,
    resume_to_markdown,
    resume_to_text,
)
from .validators import errors as blocking_errors
from .validators import (
    format_findings,
    is_thin_profile,
    strip_invented_entry_facts,
    validate,
)


def _bullet_groups(resume):
    """Yield mutable bullet lists in rendered order."""
    for section in resume.sections:
        for entry in section.entries:
            if entry.bullets:
                yield section, entry, entry.bullets
            for role in entry.roles:
                if role.bullets:
                    yield section, entry, role.bullets


def _prune_empty_resume_parts(resume) -> None:
    """Remove entry/section shells left after conservative whole-bullet cuts."""
    for section in resume.sections:
        if section.kind not in ("experience", "projects"):
            continue
        kept = []
        for entry in section.entries:
            entry.roles = [role for role in entry.roles if role.bullets]
            if entry.bullets or entry.roles or entry.detail_lines:
                kept.append(entry)
        section.entries = kept
    resume.sections = [section for section in resume.sections
                       if section.entries or section.lines]


def compact_resume_to_fit(resume, style: StyleSpec, *, job_text: str = "",
                          skill_requirements: list | None = None,
                          job_title: str = "") -> tuple[object, dict]:
    """Fit a résumé by dropping low-relevance whole bullets, never rewriting.

    The model's bounded repair loop can still miss pagination because it cannot
    see Word's line wrapping. This deterministic finalizer keeps ATS-bearing
    bullets first and removes only complete evidence units. It never shortens a
    sentence, changes a claim, or touches an academic CV.
    """
    before = page_fit(resume, style)
    report = {
        "applied": False,
        "removed_bullets": 0,
        "before_lines": before["estimated_lines"],
        "after_lines": before["estimated_lines"],
        "line_budget": before["line_budget"],
        "fits": before["fits"],
    }
    if resume.document_type == "cv" or before["fits"]:
        return resume, report

    compacted = deepcopy(resume)
    keywords = extract_keywords(job_text, skill_requirements, job_title)
    removed = 0

    while not page_fit(compacted, style)["fits"]:
        candidates = []
        ordinal = 0
        total_bullets = 0
        for section, entry, bullets in _bullet_groups(compacted):
            for index, bullet in enumerate(bullets):
                total_bullets += 1
                # A strong/partial posting term is a mandatory inclusion target.
                # If every remaining bullet carries one, stop and surface the
                # residual overflow for human selection instead of undoing the
                # evidence-aware ATS policy.
                if supported_keyword_coverage(
                        bullet.text, skill_requirements).get("matched"):
                    continue
                # Prefer trimming a second/third bullet from an entry. Lone
                # bullets are considered only after those, and the final
                # evidence-bearing bullet is never removed.
                candidates.append((
                    0 if len(bullets) > 1 else 1,
                    keyword_relevance(bullet.text, keywords),
                    -ordinal,
                    section, entry, bullets, index,
                ))
                ordinal += 1
        if not candidates or total_bullets <= 1:
            break
        candidates.sort(key=lambda item: item[:3])
        _single, _relevance, _order, _section, _entry, bullets, index = candidates[0]
        bullets.pop(index)
        removed += 1
        _prune_empty_resume_parts(compacted)
        if not compacted.sections:
            # A résumé with no sections is invalid. Restore the original and
            # leave the explicit page gate in place for manual correction.
            return resume, report

    after = page_fit(compacted, style)
    report.update(
        applied=bool(removed),
        removed_bullets=removed,
        after_lines=after["estimated_lines"],
        fits=after["fits"],
    )
    return compacted, report


def assemble(raw_text: str, *, profile: dict | None = None,
             style: StyleSpec | None = None, job_text: str = "",
             skill_requirements: list | None = None, job_title: str = "",
             years_experience: float | None = None,
             today: date | None = None, auto_compact: bool = True) -> dict:
    """Turn one builder response into the full document bundle.

    Raises ValueError when the response is not a usable spec. The caller treats
    that as repairable feedback rather than a crash: "your JSON was malformed"
    is exactly the kind of thing a repair pass fixes.
    """
    style = style or get_style()
    application = parse_application(raw_text)
    resume, letter = application.resume, application.cover_letter
    if auto_compact:
        resume, compaction = compact_resume_to_fit(
            resume, style, job_text=job_text,
            skill_requirements=skill_requirements, job_title=job_title)
        application.resume = resume
    else:
        fit = page_fit(resume, style)
        compaction = {
            "applied": False,
            "removed_bullets": 0,
            "before_lines": fit["estimated_lines"],
            "after_lines": fit["estimated_lines"],
            "line_budget": fit["line_budget"],
            "fits": fit["fits"],
        }

    # The letter date is a fact about now, not a judgement — models reliably get
    # it wrong (a live run dated a July 2026 letter "October 24, 2025"), and a
    # misdated letter is an immediate credibility problem. Always overwrite it.
    letter.date = (today or date.today()).strftime("%B %-d, %Y")

    # Unsupported standalone facts are deleted before validation rather than
    # gated on: removal is unambiguous and can only make the document more
    # truthful, and repeated live runs showed the model restoring them every
    # pass because it knows them independently of the profile.
    removed = strip_invented_entry_facts(resume, profile or {})
    findings = removed + validate(application, profile or {}, style)
    resume_text = resume_to_text(resume)
    ats = score_application(
        resume_text + "\n" + cover_letter_to_text(letter),
        job_text, skill_requirements, job_title, years_experience,
        supported_document_text=resume_text)

    blocking = blocking_errors(findings)
    return {
        "thin_profile": is_thin_profile(findings),
        # Markdown views keep the existing preview/report surfaces working.
        "resume": resume_to_markdown(resume),
        "cover_letter": cover_letter_to_markdown(letter),
        "coverage_notes": "\n".join(f"- {n}" for n in resume.coverage_notes),
        # The spec is the durable artifact — every other view derives from it.
        "spec": application.to_dict(),
        "resume_text": resume_text,
        "findings": [f.to_dict() for f in findings],
        "findings_text": format_findings(findings),
        "blocking_count": len(blocking),
        "ats": ats,
        "page_fit": page_fit(resume, style),
        "compaction": compaction,
    }


def rule_feedback(bundle: dict) -> str:
    """The concrete, checkable instruction list handed to a repair pass.

    Deliberately not prose. Every line is either a rule the code verified was
    broken or a keyword the code verified was absent, so the generator is being
    corrected by measurements rather than by opinion.
    """
    parts: list[str] = []
    findings = bundle.get("findings") or []
    errors = [f for f in findings if f.get("severity") == "error"]
    warnings = [f for f in findings if f.get("severity") != "error"]

    if errors:
        parts.append("BLOCKING RULE VIOLATIONS — every one of these must be fixed:")
        parts += [f"- ({f['rule']}) {f['location']}: {f['message']}" for f in errors[:25]]
        if any(f["rule"] == "invented_entry_fact" for f in errors):
            # Repeatedly observed: the model knows the fact is true in the world
            # (a university's real city) and re-adds it every pass. Knowing it is
            # not the same as having been told it, so the instruction has to be
            # an explicit deletion rather than a note that it is unsupported.
            parts.append(
                "  → For every invented_entry_fact above: DELETE that field. Set it "
                "to an empty string. Do not substitute a different value, and do "
                "not restore it from your own knowledge — if the profile does not "
                "state it, it does not go on the document.")
    if warnings:
        parts.append("\nIMPROVEMENTS — apply the ones the evidence supports:")
        parts += [f"- ({f['rule']}) {f['location']}: {f['message']}" for f in warnings[:15]]

    ats = bundle.get("ats") or {}
    if ats:
        parts.append(
            f"\nATS KEYWORD COVERAGE: {ats.get('rate')}% against a "
            f"{ats.get('target')}% target for this candidate.")
        missing = ats.get("missing_hard_skills") or []
        if missing:
            parts.append(
                "Missing hard skills, highest posting frequency first: "
                + ", ".join(missing[:12])
                + ".\nWork in ONLY the ones the profile genuinely evidences — using the "
                  "posting's exact wording. Put the rest in coverage_notes.")
        supported = ats.get("supported") or {}
        supported_missing = supported.get("missing") or []
        if supported_missing:
            parts.append(
                "Profile-supported posting terms that MUST appear verbatim: "
                + ", ".join(supported_missing[:16])
                + ". Strong and partial evidence both qualify; phrase partial "
                  "support accurately without claiming direct mastery.")

    fit = bundle.get("page_fit") or {}
    if fit and not fit.get("fits", True):
        parts.append(
            f"\nLENGTH: about {fit['estimated_lines']} lines against a "
            f"{fit['line_budget']}-line budget. Cut roughly "
            f"{fit['overflow_lines']} lines by dropping the least relevant "
            f"bullets and entries — never by shortening below a complete thought.")
    return "\n".join(parts) if parts else "No rule violations detected."


def meets_bar(bundle: dict, *, require_ats: bool = True) -> bool:
    """Deterministic readiness: no blocking violations, and ATS target met.

    This replaces a model's self-reported quality score as the gate. A number the
    code computes cannot be argued up by the model being graded.
    """
    if bundle.get("blocking_count", 0) > 0:
        return False
    if require_ats and not (bundle.get("ats") or {}).get("meets_target", True):
        return False
    return True
