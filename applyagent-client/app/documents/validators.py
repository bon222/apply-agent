"""Deterministic rule checks over a parsed spec.

The source guides state that almost 90% of résumés are rejected first for
formatting and consistency defects. Every rule in that class is mechanical, so
none of them belong to a language model. This module turns them into code.

Severity is the contract with the repair loop:

    error    a documented, certain violation — blocks approval and is fed back
             to the generator as a concrete instruction
    warning  a heuristic or a matter of degree — reported, never blocking

Checks that could plausibly misfire on legitimate writing are warnings on
purpose. A validator that blocks good output is worse than one that misses.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from .profile_view import SECTION_SPEC, iter_profile_bullets
from .schema import ApplicationSpec, ResumeSpec
from .style import StyleSpec, get_style
from .text_renderer import page_fit, resume_to_text

# --- rule data ---------------------------------------------------------------

BANNED_OPENERS = (
    "assisted", "responsible for", "supported", "helped", "duties included",
    "worked on", "tasked with", "in charge of",
)

PRONOUNS = re.compile(r"\b(I|me|my|mine|we|us|our|ours)\b")

# Past-tense forms that do not end in -ed; needed so the tense check does not
# flag "Led a team" as present tense.
IRREGULAR_PAST = frozenset("""
led built wrote taught ran oversaw drove grew won held made set spoke sold
brought built chose found gave kept left met paid put read sent shot spent
stood took thought understood withdrew began broke chose drew fell knew rose
rebuilt rewrote retaught rethought sought dealt fed
""".split())

# Deliberately empty. This once listed -ed words treated as adjectives rather
# than verbs ("advanced", "automated", "distributed", …) — but every one of them
# is also a perfectly good past-tense verb, and the tense check only ever looks
# at a bullet's FIRST word, where an -ed word is the action verb essentially
# without exception. The list produced false positives ("Automated a manual rate
# audit" read as present tense) and protected against nothing, since an
# adjective-led bullet already fails the action-verb check.
ED_ADJECTIVES: frozenset[str] = frozenset()

ALWAYS_SINGULAR = ("feedbacks", "advices", "trainings", "guidances",
                   "informations", "knowledges", "impacts", "researches")

MISSPELLINGS = {
    r"\bliason\b": "liaison",
    r"\bentrepreneural\b": "entrepreneurial",
    r"\bweb site\b": "website",
    r"\banalysises\b": "analyses",
    r"\bPower Point\b": "PowerPoint",
    r"\bPowerpoint\b": "PowerPoint",
    r"\bpowerpoint\b": "PowerPoint",
}

FORBIDDEN_PII = (
    "date of birth", "marital status", "social security", "ssn:",
    "nationality:", "gender:", "ethnicity:", "religion:", "citizenship status",
    "photograph attached",
)

UNSUPPORTED_CLAIMS = (
    "good communication skills", "great leader", "best candidate for the job",
    "team player", "hard worker", "go-getter", "think outside the box",
    "results-driven professional", "excellent communication skills",
)

ACTION_VERBS = frozenset("""
accomplished achieved acted adapted addressed adjusted administered advanced
advertised advised advocated aided aligned allocated analyzed appointed
applied appraised approved arranged articulated assembled assessed assigned
assisted attained audited authored automated balanced budgeted built
calculated catalogued categorized centralized charted clarified classified
coached coded collaborated collected combined communicated compared compiled
composed computed conceived conceptualized concluded condensed conducted
configured conserved considered consolidated constructed consulted contracted
contributed controlled converted conveyed convinced coordinated corrected
corresponded counseled created critiqued cultivated customized debated
debugged decided defined delegated delivered demonstrated deployed designed
detected determined developed devised diagnosed directed discovered discussed
displayed distilled distributed documented drafted edited educated enabled
encouraged enforced engineered enhanced enlisted ensured established estimated
evaluated examined executed expanded expedited experimented explained explored
expressed facilitated familiarized filed focused forecasted formulated founded
gathered generated governed guided handled headed hired identified illustrated
implemented improved incorporated increased individualized influenced informed
initiated inspected inspired installed instilled instituted instructed
integrated interpreted interviewed introduced invented investigated launched
lectured led leveraged listened located logged maintained managed marketed
measured mediated mentored merged migrated mobilized moderated modeled
modified monitored motivated navigated negotiated normalized obtained
onboarded operated optimized orchestrated ordered organized overhauled oversaw
participated performed persuaded pioneered planned prepared presented presided
prioritized processed produced programmed projected promoted proposed
prototyped proved provided publicized published qualified quantified
reconciled recommended recruited redesigned reduced refactored regulated
rehabilitated reinforced remodeled reorganized repaired replaced reported
represented researched resolved responded restored restructured retrieved
revamped reviewed revised revitalized scaled scheduled scrutinized searched
secured selected sequenced shaped shipped simplified solicited solved sourced
specialized standardized strategized streamlined strengthened structured
studied suggested summarized supervised supplied surveyed synthesized
systematized taught tested tested trained transformed translated transmitted
triaged tutored upgraded utilized validated verified wrote
architected benchmarked championed drove instrumented owned partnered
productionized profiled spearheaded tuned fine-tuned
cut ran won led met set held made sold grew wrote drew chose sent kept
brought built found gave paid put read spent stood took taught thought
synthesized precepted onboarded piloted staffed scoped fielded briefed
rebuilt rewrote redesigned reimplemented rearchitected relaunched repositioned
parsed flagged greeted stocked replenished merchandised served assisted
escalated reconciled tracked logged shadowed observed cared supervised
proposed drafted revised curated moderated hosted chaired convened
""".split())

# Verbs whose past and present forms are identical. Without these the tense
# check cannot tell "Cut costs" in a current role (correct) from the same words
# in a finished one (also correct) — so both are accepted for these only.
TENSE_INVARIANT = frozenset("cut set put read run hit split spread cost let quit".split())


# Present → past for verbs the -ed rule cannot reach. Without these the bank
# rejects "Lead", "Build" and "Identify", which are all correct present-tense
# openers for a current role.
IRREGULAR_PRESENT = {
    "lead": "led", "build": "built", "write": "wrote", "teach": "taught",
    "run": "ran", "oversee": "oversaw", "drive": "drove", "grow": "grew",
    "win": "won", "hold": "held", "make": "made", "sell": "sold", "speak": "spoke",
    "bring": "brought", "choose": "chose", "find": "found", "give": "gave",
    "keep": "kept", "leave": "left", "meet": "met", "pay": "paid", "send": "sent",
    "spend": "spent", "stand": "stood", "take": "took", "think": "thought",
    "understand": "understood", "begin": "began", "draw": "drew", "know": "knew",
    "rise": "rose", "seek": "sought", "deal": "dealt", "feed": "fed",
}


def _verb_known(word: str) -> bool:
    """Bank membership, tolerant of tense.

    The bank is written in past tense, but current roles legitimately take
    present tense, so a literal lookup would warn on every bullet in a current
    role. Both directions of the -ed inflection are tried, plus the head of a
    hyphenated compound ("fine-tuned").
    """
    low = (word or "").lower()
    if not low:
        return False
    if low in ACTION_VERBS:
        return True
    if IRREGULAR_PRESENT.get(low) in ACTION_VERBS:
        return True
    if any(c in ACTION_VERBS for c in (low + "ed", low + "d", low.rstrip("e") + "ed")):
        return True
    # identify → identified, qualify → qualified
    if low.endswith("y") and (low[:-1] + "ied") in ACTION_VERBS:
        return True
    if low.endswith("ed") and any(
            c in ACTION_VERBS for c in (low[:-2], low[:-1], low[:-2] + "e")):
        return True
    # Third-person singular ("Directs", "Negotiates", "Standardizes"). Wrong voice
    # for a résumé, but it is still a real verb — the voice itself is reported
    # separately so the bank warning does not fire on top of it.
    if low.endswith("es") and _verb_known(low[:-2]):
        return True
    if low.endswith("s") and not low.endswith("ss") and _verb_known(low[:-1]):
        return True
    if "-" in low:
        return _verb_known(low.rsplit("-", 1)[-1])
    return False


def _is_third_person(word: str) -> bool:
    """"Directs" rather than the résumé-standard "Direct".

    The stem is checked with the tense-tolerant lookup, not raw bank membership:
    the bank is written in past tense, so "direct" is absent from it even though
    "directed" is present.
    """
    low = (word or "").lower()
    if not low.endswith("s") or low.endswith("ss") or low in TENSE_INVARIANT:
        return False
    if low.endswith("es") and _verb_known(low[:-2]):
        return True
    return _verb_known(low[:-1])


@dataclass
class Finding:
    rule: str
    severity: str          # error | warning
    location: str
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


def _first_word(text: str) -> str:
    match = re.match(r"\s*([A-Za-z][A-Za-z'-]*)", text or "")
    return match.group(1) if match else ""


def _is_past_tense(word: str) -> bool:
    low = word.lower()
    if low in IRREGULAR_PAST:
        return True
    return low.endswith("ed") and low not in ED_ADJECTIVES


_NUMBER = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*([kKmMbB])?\b")
_MAGNITUDE = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}


def _numbers(text: str) -> set[str]:
    """Figures in a single canonical form.

    Magnitude suffixes are expanded so a profile's "$180k" and a résumé's
    "$180,000" compare equal — they are the same fact written two ways, and
    treating them as different reported honest work as fabricated.
    """
    out: set[str] = set()
    for raw, suffix in _NUMBER.findall(text or ""):
        clean = raw.replace(",", "")
        try:
            value = float(clean)
        except ValueError:
            continue
        if suffix:
            value *= _MAGNITUDE[suffix.lower()]
        out.add(f"{value:.10g}")
    return out


def _profile_index(profile: dict) -> dict:
    """Flatten the profile into the lookup structures the checks need.

    Bullet ids come from `profile_view.iter_profile_bullets`, the same generator
    that labelled them for the builder — so an id the model echoes back always
    resolves, and the two sides cannot drift apart.
    """
    bullets = dict(iter_profile_bullets(profile))
    corpus: list[str] = list(bullets.values())

    for section in SECTION_SPEC:
        for item in profile.get(section) or []:
            if not isinstance(item, dict):
                continue
            for key in ("company", "title", "institution", "school", "name",
                        "degree", "field", "location", "start", "end", "grade",
                        "dates", "descriptor", "organization", "study_abroad"):
                if item.get(key):
                    corpus.append(str(item[key]))
            corpus.extend(str(t) for t in item.get("tech") or [])

    for key in ("skills", "publications", "conferences", "coursework"):
        corpus.extend(str(item) for item in profile.get(key) or [])
    for key in ("awards", "certifications", "memberships", "languages"):
        for item in profile.get(key) or []:
            if isinstance(item, dict):
                corpus.extend(str(v) for v in item.values() if v)
            else:
                corpus.append(str(item))

    personal = profile.get("personal") or {}
    for value in personal.values():
        if isinstance(value, str):
            corpus.append(value)
        elif isinstance(value, list):
            corpus.extend(str(v) for v in value)
    return {"bullets": bullets, "corpus": " \n".join(corpus)}


# --- individual check groups -------------------------------------------------

# Citations are reproduced verbatim in a fixed style; grading them as
# accomplishment statements (action verb, metric, impact) is a category error.
CITATION_SECTIONS = ("PUBLICATION", "CONFERENCE", "PRESENTATION")


def _is_citation_section(name: str) -> bool:
    return any(marker in (name or "") for marker in CITATION_SECTIONS)


def check_bullets(spec: ResumeSpec) -> list[Finding]:
    findings: list[Finding] = []
    seen_verbs: dict[str, str] = {}

    for section in spec.sections:
        if _is_citation_section(section.name):
            continue
        for entry in section.entries:
            contexts = [("", entry.bullets, None)]
            contexts += [(role.title, role.bullets, role.dates) for role in entry.roles]
            for title, bullets, dates in contexts:
                where = " / ".join(p for p in (section.name, entry.org, title) if p)
                current_role = bool(dates and re.search(r"present|current", dates, re.I))
                if bullets and len(bullets) > 6:
                    findings.append(Finding(
                        "bullet_count", "warning", where,
                        f"{len(bullets)} bullets; the guides cap a role at 3–5"))
                for bullet in bullets:
                    findings.extend(
                        _check_one_bullet(bullet.text, where, current_role, seen_verbs))
    return findings


def _check_one_bullet(text: str, where: str, current_role: bool,
                      seen_verbs: dict[str, str]) -> list[Finding]:
    out: list[Finding] = []
    stripped = (text or "").strip()
    if not stripped:
        return out
    snippet = stripped[:60]

    if stripped.endswith("."):
        out.append(Finding("bullet_period", "error", where,
                           f"bullet ends with a period: “{snippet}…”"))
    pronoun = PRONOUNS.search(stripped)
    if pronoun:
        out.append(Finding("pronoun", "error", where,
                           f"personal pronoun “{pronoun.group(0)}” in: “{snippet}…”"))
    low = stripped.lower()
    for opener in BANNED_OPENERS:
        if low.startswith(opener):
            out.append(Finding("banned_opener", "error", where,
                               f"bullet opens with “{opener}”: “{snippet}…”"))
            break

    first = _first_word(stripped)
    if not first:
        out.append(Finding("verb_start", "error", where,
                           f"bullet does not start with a word: “{snippet}…”"))
        return out
    if not first[0].isupper():
        out.append(Finding("verb_start", "error", where,
                           f"bullet does not start with a capital letter: “{snippet}…”"))
    known = _verb_known(first)
    if not known:
        out.append(Finding("verb_bank", "warning", where,
                           f"“{first}” is not in the action-verb bank"))

    if _is_third_person(first):
        stem = first[:-2] if first.lower().endswith("es") else first[:-1]
        out.append(Finding("verb_voice", "error", where,
                           f"résumé bullets take the bare verb, not third person: "
                           f"write “{stem}” not “{first}”"))
        return out

    # Tense is only wrong in one direction.
    #
    # A finished role can never take present tense — you do not currently do a
    # job you have left. But a CURRENT role legitimately takes both: present for
    # ongoing responsibilities ("Direct a 34-person team"), past for a completed
    # achievement within it ("Led the SAP migration, delivered on schedule").
    # Demanding present tense throughout a current role forced genuinely wrong
    # grammar — a live run was told to rewrite four correct past-tense
    # accomplishments — so only the impossible direction is an error.
    past = _is_past_tense(first)
    if first.lower() in TENSE_INVARIANT:
        pass  # identical in both tenses — no tense claim can be made
    elif not current_role and not past and known:
        out.append(Finding("tense", "error", where,
                           f"this role has ended, so its bullets take past tense; "
                           f"“{first}” is present"))

    key = first.lower()
    if key in seen_verbs and seen_verbs[key] != where:
        out.append(Finding("verb_repeat", "warning", where,
                           f"action verb “{first}” is reused (also in {seen_verbs[key]})"))
    seen_verbs.setdefault(key, where)

    if not _numbers(stripped) and not re.search(
            r"\b(increas|reduc|enabl|generat|streamlin|deliver|expand|improv|"
            r"accelerat|eliminat|sav|cut|driv|boost)\w*", low):
        out.append(Finding("bullet_rung", "warning", where,
                           f"no metric and no impact clause: “{snippet}…”"))
    return out


def check_consistency(spec: ResumeSpec) -> list[Finding]:
    """Cross-document uniformity — the documented top rejection cause."""
    findings: list[Finding] = []
    text = resume_to_text(spec)

    dates = []
    for section in spec.sections:
        for entry in section.entries:
            for role in entry.roles:
                if role.dates:
                    dates.append(role.dates)
            if entry.secondary_right:
                dates.append(entry.secondary_right)
    numeric = [d for d in dates if re.search(r"\b\d{1,2}/\d{4}\b", d)]
    worded = [d for d in dates if re.search(r"[A-Za-z]{3,9}\s+\d{4}", d)]
    if numeric and worded:
        findings.append(Finding(
            "date_format", "error", "document",
            f"mixed date formats: {numeric[0]!r} vs {worded[0]!r} — pick one"))

    dashes = {d for d in ("–", "—", " - ") if any(d in v for v in dates)}
    if len(dashes) > 1:
        findings.append(Finding("dash_style", "error", "document",
                                f"mixed date dash characters: {sorted(dashes)}"))

    if re.search(r"\(\d{3}\)\s*-\s*\d{3}", text):
        findings.append(Finding(
            "phone_format", "error", "contact",
            "phone mixes parentheses and a hyphen; use (201) 267-7777 or 201-267-7777"))

    if re.search(r"\b([A-Z]{2}),\s*\1\b", text):
        findings.append(Finding("state_abbrev", "error", "document",
                                "city abbreviated as a state code (write “New York, NY”)"))

    for pattern, correct in MISSPELLINGS.items():
        if re.search(pattern, text):
            findings.append(Finding("spelling", "error", "document",
                                    f"spelling: use “{correct}”"))
    # Lowercase and mid-line only. "Lead a 3-person project" at the start of a
    # bullet is the correct present tense for a current role, and flagging it
    # contradicted the tense rule that had just demanded it.
    if re.search(r"(?m)(?<!^)(?<!^ )\blead\b(?=\s+(?:a|an|the|\d))", text):
        findings.append(Finding("spelling", "warning", "document",
                                "“lead” used where the past tense “led” is likely meant"))
    for word in ALWAYS_SINGULAR:
        if re.search(rf"\b{word}\b", text, re.I):
            findings.append(Finding("plural", "error", "document",
                                    f"“{word}” is always singular"))
    return findings


def check_content_rules(spec: ResumeSpec, style: StyleSpec) -> list[Finding]:
    findings: list[Finding] = []
    text = resume_to_text(spec)
    low = text.lower()

    if "references available upon request" in low:
        findings.append(Finding("references", "error", "document",
                                "remove “References available upon request”"))
    for item in FORBIDDEN_PII:
        if item in low:
            findings.append(Finding("forbidden_pii", "error", "document",
                                    f"remove personal detail: “{item}”"))
    if re.search(r"languages?\s*:[^\n]*\benglish\b", low):
        findings.append(Finding("english_language", "error", "skills",
                                "do not list English as a language"))
    if re.search(r"\bms office\b|\bmicrosoft office\b(?!\s*:)", low):
        findings.append(Finding(
            "ms_office", "warning", "skills",
            "list specific applications (Microsoft Office: Word, PowerPoint, Excel)"))

    for match in re.finditer(r"gpa[^0-9]{0,12}(\d\.\d{1,2})", low):
        if float(match.group(1)) < style.gpa_floor:
            findings.append(Finding(
                "gpa_floor", "error", "education",
                f"GPA {match.group(1)} is below {style.gpa_floor}; omit it"))

    for section in spec.sections:
        if "INTEREST" in section.name:
            items = [i for line in section.lines for i in line.split(",")]
            if len(items) > 4:
                findings.append(Finding("interest_count", "warning", section.name,
                                        f"{len(items)} interests; the guides cap this at 3–4"))

    # A CV is a comprehensive document — the source guide states its length is
    # flexible, in explicit contrast to the résumé's one-page limit. Holding an
    # academic CV to a résumé budget was forcing it to delete publications.
    #
    # The type is inferred from content as well as from the declared field: a
    # document carrying PUBLICATIONS or CONFERENCES sections is a CV whatever it
    # calls itself, and live runs showed the label being set wrong far more often
    # than the sections were.
    if spec.document_type == "cv" or any(
            _is_citation_section(s.name) for s in spec.sections):
        return findings

    fit = page_fit(spec, style)
    if not fit["fits"]:
        findings.append(Finding(
            "page_budget", "error", "document",
            f"content is ~{fit['estimated_lines']} lines against a {fit['line_budget']}-line "
            f"budget (~{fit['estimated_pages']} pages); cut {fit['overflow_lines']} lines"))
    elif fit["estimated_lines"] < 0.6 * fit["line_budget"]:
        # Under-filling is the failure mode nobody checks for. A live run trimmed
        # a 14-year director down to two of four employers and finished at 0.89
        # pages, leaving real evidence on the table for no reason. White space is
        # not a virtue when the page is already paid for.
        findings.append(Finding(
            "page_underfill", "warning", "document",
            f"only ~{fit['estimated_lines']} of {fit['line_budget']} available lines "
            f"are used (~{fit['estimated_pages']} pages). There is room for roughly "
            f"{fit['line_budget'] - fit['estimated_lines']} more lines — restore the "
            f"strongest omitted roles, bullets, or a section such as ADDITIONAL "
            f"EXPERIENCE rather than leaving the page half empty"))
    return findings


# Tokens too generic to prove anything about provenance.
_GROUNDING_STOPWORDS = frozenset("""
present current expected remaining summer fall winter spring january february
march april may june july august september october november december
""".split())


def _unsupported_tokens(value: str, corpus_normalized: str) -> list[str]:
    """Significant words in `value` that appear nowhere in the profile."""
    out = []
    for token in re.findall(r"[A-Za-z][A-Za-z'-]{3,}", value or ""):
        low = token.lower()
        if low in _GROUNDING_STOPWORDS or low in corpus_normalized:
            continue
        out.append(token)
    return out


def check_grounding(spec: ResumeSpec, profile: dict) -> list[Finding]:
    """Mechanical provenance: every bullet traces to a real profile bullet, every
    number traces to real profile text, and entry-level facts are not invented."""
    findings: list[Finding] = []
    if not profile:
        return findings
    index = _profile_index(profile)
    known, corpus = index["bullets"], index["corpus"]
    corpus_numbers = _numbers(corpus)
    corpus_normalized = corpus.lower()

    for section in spec.sections:
        for entry in section.entries:
            base = " / ".join(p for p in (section.name, entry.org) if p)

            # Locations and degree lines are copied from the profile or invented.
            # A live run produced "West Lafayette, IN" for a university whose
            # location the profile never stated — correct in the world, but not
            # a fact this system was given, which is exactly what must not ship.
            for field, label in ((entry.right, "location/date"),
                                 (entry.secondary, "degree line")):
                missing = _unsupported_tokens(field, corpus_normalized)
                if missing and len(missing) == len(
                        re.findall(r"[A-Za-z][A-Za-z'-]{3,}", field or "")):
                    findings.append(Finding(
                        "invented_entry_fact", "error", base,
                        f"{label} “{field}” appears nowhere in the profile"))
                elif missing:
                    findings.append(Finding(
                        "invented_entry_fact", "warning", base,
                        f"{label} “{field}” contains unsupported term(s): "
                        f"{', '.join(missing[:4])}"))

            # Figures are checked against the whole profile entry the bullets
            # came from, not one bullet: a résumé legitimately merges two source
            # bullets, and scoping to a single one produced false positives.
            prefixes = {bullet.source_id.rsplit(".b", 1)[0]
                        for bullet in entry.all_bullets() if bullet.source_id}
            entry_source = " ".join(
                text for bid, text in known.items()
                if bid.rsplit(".b", 1)[0] in prefixes)

            for title, bullets in ([("", entry.bullets)]
                                   + [(r.title, r.bullets) for r in entry.roles]):
                where = " / ".join(p for p in (section.name, entry.org, title) if p)
                for bullet in bullets:
                    source = known.get(bullet.source_id, "") if bullet.source_id else ""
                    if bullet.source_id and not source:
                        findings.append(Finding(
                            "unknown_source", "error", where,
                            f"source_id “{bullet.source_id}” is not a profile bullet"))
                    elif not bullet.source_id:
                        findings.append(Finding(
                            "missing_source", "warning", where,
                            f"bullet has no source_id: “{bullet.text[:50]}…”"))
                    allowed = _numbers(source) | _numbers(entry_source)
                    for number in _numbers(bullet.text) - allowed:
                        severity = "warning" if number in corpus_numbers else "error"
                        note = ("comes from a different part of the profile"
                                if severity == "warning"
                                else "does not appear anywhere in the profile")
                        findings.append(Finding(
                            "unsupported_metric", severity, where,
                            f"figure “{number}” {note}"))
    return findings


def check_cover_letter(spec) -> list[Finding]:
    findings: list[Finding] = []
    if not spec:
        return findings
    count = len(spec.paragraphs)
    if not 3 <= count <= 4:
        findings.append(Finding("cl_paragraphs", "error", "cover letter",
                                f"{count} paragraphs; the guide requires 3–4"))
    words = spec.word_count()
    if words > 400:
        findings.append(Finding("cl_length", "error", "cover letter",
                                f"{words} words; keep it under 400 and on one page"))
    elif words < 250:
        findings.append(Finding(
            "cl_length", "warning", "cover letter",
            f"only {words} words; the guide asks for 250–400. Expand the body "
            f"paragraph with a concrete outcome rather than padding the opening"))

    body = " ".join(spec.paragraphs).lower()
    for claim in UNSUPPORTED_CLAIMS:
        if claim in body:
            findings.append(Finding(
                "cl_generic_claim", "error", "cover letter",
                f"unsupported general claim “{claim}” — back it with a specific example"))
    if PRONOUNS.search(spec.salutation or ""):
        findings.append(Finding("cl_salutation", "warning", "cover letter",
                                "salutation looks malformed"))
    if spec.format == "block" and not spec.recipient_lines:
        findings.append(Finding("cl_recipient", "warning", "cover letter",
                                "block format has no recipient block"))
    if not spec.signature:
        findings.append(Finding("cl_signature", "warning", "cover letter",
                                "letter is unsigned"))
    return findings


#: Below this many citable profile lines there is simply not enough raw material
#: to build a strong document, no matter how well the generator performs.
THIN_PROFILE_BULLETS = 10


def strip_invented_entry_facts(spec: ResumeSpec, profile: dict) -> list[Finding]:
    """Delete entry fields with zero support in the profile, and say so.

    Some fabrications are stubborn: across repeated live runs the model kept
    restoring a university's real city because it *knows* the city, even when
    told the profile never supplied it. Blocking forever punishes the candidate
    for a fact the system simply was not given.

    Removal is safe precisely here and nowhere else — the field is a standalone
    location or degree line with no supporting token anywhere in the profile, so
    deleting it can only make the document more truthful. Bullets and metrics are
    never auto-edited; those still gate, because rewriting them is a judgement.
    """
    notes: list[Finding] = []
    if not profile:
        return notes
    corpus_normalized = _profile_index(profile)["corpus"].lower()

    for section in spec.sections:
        if section.kind == "oneline":
            continue          # the whole line is the content; never gut it
        for entry in section.entries:
            for field in ("right", "secondary"):
                value = getattr(entry, field)
                words = re.findall(r"[A-Za-z][A-Za-z'-]{3,}", value or "")
                if not words:
                    continue
                if len(_unsupported_tokens(value, corpus_normalized)) == len(words):
                    setattr(entry, field, "")
                    notes.append(Finding(
                        "removed_invented_fact", "warning",
                        " / ".join(p for p in (section.name, entry.org) if p),
                        f"removed “{value}” — it appears nowhere in the profile. "
                        f"Add it to the profile if it is correct"))
    return notes


def check_profile_depth(profile: dict) -> list[Finding]:
    """Distinguish "the generator did badly" from "the profile is thin".

    A candidate with one job and two bullets cannot be written into a strong
    résumé, and blocking them forever punishes the wrong thing. This reports the
    real cause so the reviewer's low score can be interpreted, and so the human
    is told what would actually help.
    """
    if not profile:
        return []
    count = len(dict(iter_profile_bullets(profile)))
    if count >= THIN_PROFILE_BULLETS:
        return []
    return [Finding(
        "thin_profile", "warning", "profile",
        f"the profile holds only {count} usable bullet(s); a stronger document "
        f"needs more source material. Add accomplishments, projects, activities, "
        f"or coursework to the profile — no amount of rewriting can substitute "
        f"for evidence that is not there")]


def is_thin_profile(findings: list[Finding]) -> bool:
    return any(f.rule == "thin_profile" for f in findings)


def validate(application: ApplicationSpec, profile: dict | None = None,
             style: StyleSpec | None = None) -> list[Finding]:
    """Run every check. Errors first, so a truncated report still shows blockers."""
    style = style or get_style()
    resume = application.resume
    findings = (
        check_bullets(resume)
        + check_consistency(resume)
        + check_content_rules(resume, style)
        + check_grounding(resume, profile or {})
        + check_cover_letter(application.cover_letter)
        + check_profile_depth(profile or {})
    )
    return sorted(findings, key=lambda f: 0 if f.severity == "error" else 1)


def errors(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.severity == "error"]


def format_findings(findings: list[Finding], limit: int = 40) -> str:
    """Render findings as the concrete instruction list the repair pass receives."""
    if not findings:
        return "No rule violations detected."
    lines = []
    for finding in findings[:limit]:
        mark = "ERROR" if finding.severity == "error" else "warn "
        lines.append(f"[{mark}] ({finding.rule}) {finding.location}: {finding.message}")
    if len(findings) > limit:
        lines.append(f"… and {len(findings) - limit} more")
    return "\n".join(lines)
