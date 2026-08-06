"""Job-posting isolation and typed, source-grounded skill extraction.

The fetched page is untrusted and may contain thousands of words of navigation,
product marketing, legal copy, and related-job links.  None of that is a job
requirement.  This module establishes one analysis boundary used by screening,
fit scoring, Career Intelligence, and document ATS checks:

1. isolate the actual posting body;
2. accept only reusable capabilities, never arbitrary nouns from the page;
3. require every model-extracted capability to point back to posting text;
4. retain a deterministic, conservative fallback when the metadata model fails.

Company products can still matter as contextual keywords, but they are not
candidate strengths or gaps unless the posting explicitly frames a reusable
capability around them (for example, "iOS development" rather than "iPhone").
"""
from __future__ import annotations

import json
import re
from collections import Counter

MAX_SKILL_REQUIREMENTS = 16
SKILL_TYPES = {"hard_skill", "tool", "methodology", "domain_knowledge", "soft_skill"}
SOURCE_SECTIONS = {"required", "preferred", "responsibilities", "summary", "other"}

_ALIASES = {
    "k8s": "Kubernetes", "kubernetes": "Kubernetes",
    "amazon web services": "AWS", "aws": "AWS",
    "google cloud platform": "GCP", "gcp": "GCP",
    "microsoft azure": "Azure", "azure": "Azure",
    "continuous integration continuous delivery": "CI/CD",
    "continuous integration and continuous delivery": "CI/CD", "ci cd": "CI/CD",
    "machine learning operations": "MLOps", "mlops": "MLOps",
    "natural language processing": "NLP", "nlp": "NLP",
    "structured query language": "SQL", "sql": "SQL",
    "cross functional collaboration": "Cross-functional collaboration",
    "problem solver": "Problem solving", "solving complex problems": "Problem solving",
}

_SECTION_HEADINGS = {
    "required": re.compile(
        r"\b(minimum|basic|required|must[- ]?have|qualifications?|what you(?:'ll| will) need|"
        r"what you bring|requirements?)\b", re.I),
    "preferred": re.compile(
        r"\b(preferred|desired|nice[- ]?to[- ]?have|bonus|pluses?|good to have)\b", re.I),
    "responsibilities": re.compile(
        r"\b(responsibilities|what you(?:'ll| will) do|the role|your impact|duties|description)\b",
        re.I),
    "summary": re.compile(r"\b(summary|overview|about the role|job description)\b", re.I),
}
_BODY_ANCHOR_RE = re.compile(
    r"\b(summary|description|responsibilities|minimum qualifications|basic qualifications|"
    r"required qualifications|preferred qualifications|what you(?:'ll| will) do|"
    r"what you(?:'ll| will) need|what you bring|about the role)\b", re.I)
_STOP_RE = re.compile(
    r"^(?:#{1,3}\s*)?(?:equal opportunity|eeo(?: statement)?|accessibility|privacy|"
    r"related jobs?|similar jobs?|share this job|apply now|job alerts?)\b|"
    r"\b(?:is|are) an equal opportunity employer\b", re.I)
_MARKDOWN_LINK_RE = re.compile(r"!?\[([^\]]*)\]\((?:https?://|mailto:)[^)]+\)")
_URLISH_RE = re.compile(r"https?://|www\.|\[[^\]]*\]\(|\b(?:buy|goto)_[a-z0-9_]+\)?", re.I)
_NAV_LABEL_RE = re.compile(
    r"^(?:shop|explore|compare|buy|support|find a store|order status|financing|"
    r"personal setup|learn more|quick links?)\b", re.I)

# Bare commercial product/device names are context, not reusable candidate
# capabilities. Platform work remains expressible as iOS development, macOS
# administration, Android development, hardware repair, and so on.
_BARE_PRODUCT_CONTEXT = {
    "airpods", "apple tv", "apple vision pro", "apple watch", "echo", "galaxy",
    "iphone", "ipad", "kindle", "mac", "macbook", "macbook air", "macbook pro",
    "pixel", "playstation", "surface", "xbox",
}

_SOFT_SKILLS = {
    "communication", "collaboration", "cross-functional collaboration", "leadership",
    "teamwork", "problem solving", "critical thinking", "attention to detail",
    "adaptability", "time management", "stakeholder management", "mentoring",
    "presentation", "initiative", "ownership", "decision making", "organization",
}
_TOOLS = {
    "python", "java", "javascript", "typescript", "scala", "go", "rust", "c++", "c#",
    "sql", "r", "matlab", "bash", "excel", "tableau", "power bi", "looker", "figma",
    "salesforce", "sap", "jira", "git", "linux", "docker", "kubernetes", "terraform",
    "aws", "gcp", "azure", "pytorch", "tensorflow", "scikit-learn", "pandas", "numpy",
    "spark", "hadoop", "kafka", "airflow", "dbt", "snowflake", "databricks", "redshift",
    "bigquery", "postgres", "postgresql", "mysql", "mongodb", "cassandra", "redis",
    "jenkins", "github actions", "mlflow", "sagemaker", "react", "node.js", "django",
    "flask", "fastapi", "rest", "rpc", "graphql", "siem", "edr",
}
_METHODOLOGIES = {
    "agile", "scrum", "ci/cd", "a/b testing", "experimentation", "threat modeling",
    "incident response", "root cause analysis", "code review", "test design",
}
_HARD_SKILLS = {
    "software development", "software engineering", "software testing", "distributed systems",
    "cloud computing", "api development", "api implementation", "relational databases",
    "nosql databases", "data analysis", "data visualization", "data mining", "data modeling",
    "statistical modeling", "quantitative analysis", "machine learning", "deep learning",
    "natural language processing", "computer vision", "security engineering",
    "infrastructure security", "application security", "project management",
    "product management", "policy development", "workplace investigations",
    "employment law", "financial reporting", "campaign management", "paid social",
}
_CAPABILITY_TERMS = sorted(
    _SOFT_SKILLS | _TOOLS | _METHODOLOGIES | _HARD_SKILLS,
    key=lambda value: (-len(value), value),
)


def _compact(value, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def normalize_skill_alias(value: str) -> tuple[str, str]:
    text = _compact(value, 80)
    lookup = re.sub(r"[^a-z0-9+#]+", " ", text.lower()).strip()
    display = _ALIASES.get(lookup, text)
    key = re.sub(r"[^a-z0-9+./#-]+", " ", display.lower()).strip()
    return display, key


def _plain(value: str) -> str:
    value = _MARKDOWN_LINK_RE.sub(lambda match: match.group(1), value or "")
    value = re.sub(r"[`*_]", "", value)
    return re.sub(r"\s+", " ", value).strip()


def _heading_text(line: str) -> str:
    return _plain(re.sub(r"^\s*#{1,6}\s*", "", line).rstrip(":"))


def _section_for_heading(line: str) -> str | None:
    text = _heading_text(line)
    if len(text) > 80:
        return None
    for section, pattern in _SECTION_HEADINGS.items():
        if pattern.search(text):
            return section
    return None


def isolate_job_posting(raw_text: str) -> str:
    """Remove page chrome and retain the bounded job-content region.

    Jina markdown commonly contains an entire corporate site before the actual
    job.  The nearest H1 preceding a recognized job section is a strong generic
    boundary; plain-text pages fall back to a short lead-in before that section.
    """
    raw = str(raw_text or "").replace("\r\n", "\n")
    if not raw.strip():
        return ""
    original = raw.splitlines()
    anchor_indexes = [i for i, line in enumerate(original)
                      if line.lstrip().startswith("#") and _BODY_ANCHOR_RE.search(_heading_text(line))]
    if not anchor_indexes:
        anchor_indexes = [i for i, line in enumerate(original)
                          if _BODY_ANCHOR_RE.fullmatch(_heading_text(line))]
    start = 0
    if anchor_indexes:
        first_anchor = anchor_indexes[0]
        h1s = [i for i in range(first_anchor + 1)
               if re.match(r"^\s*#\s+\S", original[i])]
        start = h1s[-1] if h1s else max(0, first_anchor - 12)

    kept: list[str] = []
    for index, source in enumerate(original[start:], start=start):
        line = source.strip()
        if not line:
            if kept and kept[-1] != "":
                kept.append("")
            continue
        plain = _plain(line)
        if not plain or plain in {"Markdown Content:", "Job Description:"}:
            continue
        if index > start and _STOP_RE.search(plain):
            break
        if plain.startswith(("URL Source:", "Published Time:")):
            continue
        # A page without a recognized body anchor still benefits from dropping
        # obvious link-only navigation, but capability-bearing prose is kept.
        if not anchor_indexes and _MARKDOWN_LINK_RE.fullmatch(line) and _NAV_LABEL_RE.search(plain):
            continue
        kept.append(plain)

    text = "\n".join(kept)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:20000]


def _normalized_source(value: str) -> str:
    return re.sub(r"[^a-z0-9+#/.]+", " ", _plain(value).lower()).strip()


def _grounded(source_quote: str, posting: str) -> bool:
    quote = _normalized_source(source_quote)
    body = _normalized_source(posting)
    if not quote or not body:
        return False
    if quote in body:
        return True
    tokens = [token for token in quote.split() if len(token) > 2]
    if len(tokens) < 3:
        return all(token in body.split() for token in tokens)
    body_tokens = set(body.split())
    return sum(token in body_tokens for token in tokens) / len(tokens) >= 0.85


def _skill_type(label: str) -> str:
    low = label.lower()
    if low in _SOFT_SKILLS:
        return "soft_skill"
    if low in _TOOLS:
        return "tool"
    if low in _METHODOLOGIES:
        return "methodology"
    return "hard_skill"


def _frequency(label: str, posting: str) -> int:
    needle = _normalized_source(label)
    if not needle:
        return 1
    return max(1, min(5, len(re.findall(r"(?<![a-z0-9])" + re.escape(needle)
                                       + r"(?![a-z0-9])", _normalized_source(posting)))))


def _valid_capability(label: str, raw_requirement: str) -> bool:
    low = label.lower().strip()
    if (not low or _URLISH_RE.search(label) or _URLISH_RE.search(raw_requirement)
            or any(char in label for char in "[]()") or len(label.split()) > 7):
        return False
    if low in _BARE_PRODUCT_CONTEXT:
        return False
    if _NAV_LABEL_RE.search(low):
        return False
    return not re.fullmatch(r"(?:apple|google|amazon|microsoft|meta|snap|company|team|customer)s?", low)


def parse_structured_metadata(raw: str, job_text: str = "") -> dict:
    """Validate one model response against the isolated posting body.

    The model proposes labels; code decides whether they are admissible.  A
    requirement without a source-backed quote is discarded, as are URLs,
    navigation actions, company labels, and non-capability keyword types.
    """
    match = re.search(r"\{.*\}", str(raw or ""), re.DOTALL)
    if not match:
        raise ValueError("metadata response did not contain JSON")
    data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("metadata response must be an object")
    requirements = data.get("skill_requirements") or []
    if not isinstance(requirements, list):
        raise ValueError("skill_requirements must be a list")
    clean = isolate_job_posting(job_text) if job_text else ""
    collapsed: dict[str, dict] = {}
    for item in requirements[:MAX_SKILL_REQUIREMENTS * 2]:
        if not isinstance(item, dict):
            continue
        importance = _compact(item.get("importance"), 16).lower()
        if importance not in {"required", "preferred"}:
            raise ValueError("metadata response contains an unknown importance")
        category = _compact(item.get("category"), 16).lower()
        skill_type = _compact(item.get("skill_type"), 24).lower()
        if not skill_type:
            skill_type = "soft_skill" if category == "behavioral" else "hard_skill"
        if skill_type not in SKILL_TYPES:
            continue
        category = "behavioral" if skill_type == "soft_skill" else "technical"
        try:
            proposed_confidence = float(item.get("extraction_confidence", 0.0))
        except (TypeError, ValueError) as error:
            raise ValueError("extraction_confidence must be numeric") from error
        if not 0.0 <= proposed_confidence <= 1.0:
            raise ValueError("extraction_confidence must be between 0 and 1")
        display, key = normalize_skill_alias(item.get("canonical_skill"))
        source_quote = _compact(item.get("raw_requirement"), 280)
        if not display or not key or not source_quote or not _valid_capability(display, source_quote):
            continue
        if clean and not _grounded(source_quote, clean):
            continue
        source_section = _compact(item.get("source_section"), 24).lower()
        if source_section not in SOURCE_SECTIONS:
            source_section = "preferred" if importance == "preferred" else "required"
        normalized = {
            "canonical_skill": display,
            "canonical_key": key,
            "raw_requirement": source_quote,
            "importance": importance,
            "category": category,
            "skill_type": skill_type,
            "source_section": source_section,
            "frequency": _frequency(display, clean or source_quote),
            "extraction_confidence": round(proposed_confidence, 3),
        }
        old = collapsed.get(key)
        if (old is None
                or (old["importance"] == "preferred" and importance == "required")
                or (old["importance"] == importance
                    and proposed_confidence > old["extraction_confidence"])):
            collapsed[key] = normalized
    return {
        "company": _compact(data.get("company") or "Unknown", 80) or "Unknown",
        "position": _compact(data.get("position") or "Unknown", 120) or "Unknown",
        "role_family": _compact(data.get("role_family") or "Other", 100) or "Other",
        "skill_requirements": sorted(
            collapsed.values(),
            key=lambda item: (item["importance"] != "required", -item["frequency"],
                              item["canonical_key"]),
        )[:MAX_SKILL_REQUIREMENTS],
        "extractor": "hybrid_llm_v2",
    }


def _line_sections(posting: str):
    section = "summary"
    for raw in posting.splitlines():
        line = _plain(raw.lstrip("-*•·●▪◦‣> "))
        if not line:
            continue
        heading = _section_for_heading(line)
        if heading:
            section = heading
            continue
        yield section, line


def deterministic_skill_requirements(job_text: str) -> list[dict]:
    """Conservative fallback: known capabilities only, never arbitrary bullets."""
    posting = isolate_job_posting(job_text)
    candidates: dict[str, dict] = {}
    for section, line in _line_sections(posting):
        normalized_line = _normalized_source(line)
        for term in _CAPABILITY_TERMS:
            needle = _normalized_source(term)
            if not re.search(r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])",
                             normalized_line):
                continue
            display, key = normalize_skill_alias(term)
            importance = "preferred" if section == "preferred" else "required"
            item = {
                "canonical_skill": display,
                "canonical_key": key,
                "raw_requirement": _compact(line, 280),
                "importance": importance,
                "category": "behavioral" if term in _SOFT_SKILLS else "technical",
                "skill_type": _skill_type(term),
                "source_section": section if section in SOURCE_SECTIONS else "other",
                "frequency": _frequency(term, posting),
                "extraction_confidence": 0.72,
            }
            old = candidates.get(key)
            if (old is None or (old["importance"] == "preferred" and importance == "required")
                    or item["frequency"] > old["frequency"]):
                candidates[key] = item
    return sorted(
        candidates.values(),
        key=lambda item: (item["importance"] != "required", -item["frequency"],
                          item["canonical_key"]),
    )[:MAX_SKILL_REQUIREMENTS]


def deterministic_metadata(job_text: str) -> dict:
    """Presentation-safe metadata when the hosted extractor is unavailable."""
    posting = isolate_job_posting(job_text)
    raw = str(job_text or "")
    position = "Unknown"
    headings = re.findall(r"^#\s+(.+)$", raw, re.MULTILINE)
    if headings:
        position = _plain(headings[-1])[:120] or "Unknown"
    else:
        title = re.search(r"^Title:\s*(.+)$", raw, re.MULTILINE | re.I)
        if title:
            position = re.split(r"\s[-|]\s(?:Jobs?|Careers?)\b", title.group(1), 1,
                                flags=re.I)[0].strip()[:120] or "Unknown"
    company = "Unknown"
    title = re.search(r"^Title:\s*(.+)$", raw, re.MULTILINE | re.I)
    if title:
        match = re.search(r"Careers? at\s+([^|\n-]+)$", title.group(1), re.I)
        if match:
            company = _compact(match.group(1), 80) or "Unknown"
    return {
        "company": company,
        "position": position,
        "role_family": "Other",
        "skill_requirements": deterministic_skill_requirements(posting),
        "extractor": "deterministic_v2",
    }


def scorer_fallback_requirements(scored: dict) -> list[dict]:
    """Last-resort compatibility path for old scorer responses.

    Only clean, atomic terms are admitted. Whole requirement bullets and any URL
    or navigation artifacts are rejected instead of becoming false skill gaps.
    """
    candidates: list[tuple[str, str, str]] = []
    categories = (scored or {}).get("categories", {}) or {}
    for bucket, category in (("hard_skills", "technical"), ("soft_skills", "behavioral")):
        values = categories.get(bucket, {}) or {}
        for matched in values.get("matched", []) or []:
            if isinstance(matched, dict) and matched.get("term"):
                candidates.append((matched["term"], matched.get("priority", "required"), category))
        for name, importance in (("missing_required", "required"),
                                 ("missing_preferred", "preferred"), ("missing", "required")):
            candidates.extend((term, importance, category)
                              for term in values.get(name, []) or [] if isinstance(term, str))
    collapsed = {}
    for term, importance, category in candidates:
        display, key = normalize_skill_alias(term)
        if (not _valid_capability(display, term) or len(display.split()) > 5
                or len(display) > 60):
            continue
        item = {
            "canonical_skill": display, "canonical_key": key,
            "raw_requirement": _compact(term, 280),
            "importance": importance if importance in {"required", "preferred"} else "required",
            "category": category,
            "skill_type": "soft_skill" if category == "behavioral" else _skill_type(display),
            "source_section": "other", "frequency": 1,
            "extraction_confidence": 0.35,
        }
        old = collapsed.get(key)
        if old is None or (old["importance"] == "preferred" and item["importance"] == "required"):
            collapsed[key] = item
    return sorted(collapsed.values(), key=lambda item: (
        item["importance"] != "required", item["canonical_key"]))[:MAX_SKILL_REQUIREMENTS]


def requirement_inventory(requirements: list[dict]) -> dict:
    """Small deterministic diagnostic used in tests and presentation evidence."""
    counts = Counter(item.get("skill_type", "unknown") for item in requirements)
    return {"total": len(requirements), "by_type": dict(sorted(counts.items()))}
