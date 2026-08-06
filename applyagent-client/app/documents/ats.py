"""Deterministic ATS keyword coverage scoring.

The source material reports that ~75% of résumés are filtered by an applicant
tracking system before a human reads them, and recommends targeting a match
rate of at least 75%, with a stricter 80% experienced-candidate target, and effort
concentrated on **hard skills, weighted by how often they appear** in the
posting. Frequency is capped so repeated boilerplate cannot dominate the score.

That is a measurable objective, so it replaces the model's self-reported
quality score as the thing the repair loop optimises. A number the code
computes cannot be talked up by the model that is being graded.

No extra LLM call is needed: the pipeline already extracts structured
`skill_requirements` while scoring fit, and this module reuses them, falling
back to a lexicon sweep when they are unavailable.

ATS matching is literal string matching, not semantics — so this scorer is
literal too, with only light normalisation (case, punctuation, plurals, and a
small alias table for the handful of tools that are genuinely written two ways).
"""
from __future__ import annotations

import re
from collections import Counter

# Category weights follow the documented priority order:
# hard skills ≫ job title > education level > soft skills > other keywords.
WEIGHTS = {
    "hard_skills": 0.55,
    "job_title": 0.15,
    "education": 0.10,
    "soft_skills": 0.12,
    "other": 0.08,
}

TARGETS = {"entry": 75.0, "experienced": 80.0}

# Tools whose written form genuinely varies. Keep this small and specific —
# an aggressive alias table would inflate the score against a real ATS.
ALIASES = {
    "powerbi": "power bi",
    "power-bi": "power bi",
    "node.js": "nodejs",
    "node js": "nodejs",
    "c++": "cpp",
    "c#": "csharp",
    ".net": "dotnet",
    "postgresql": "postgres",
    "k8s": "kubernetes",
    "ci/cd": "cicd",
    "ci cd": "cicd",
    "scikit-learn": "scikit learn",
    "sklearn": "scikit learn",
    "tensorflow": "tensorflow",
    "restful": "rest",
    "rest api": "rest",
}

SOFT_SKILLS = (
    "communication", "collaboration", "leadership", "teamwork", "problem solving",
    "analytical", "detail oriented", "time management", "adaptability",
    "critical thinking", "stakeholder management", "mentoring", "ownership",
    "cross-functional", "presentation", "organization", "initiative",
)

EDUCATION_LEVELS = (
    ("phd", ("ph.d", "phd", "doctorate", "doctoral")),
    ("master", ("master's", "masters", "m.s.", "msc", "m.sc", "mba")),
    ("bachelor", ("bachelor's", "bachelors", "b.s.", "b.a.", "bsc", "undergraduate degree")),
)

# Hard-skill lexicon for the fallback path when structured requirements are absent.
HARD_SKILL_LEXICON = (
    "python", "sql", "java", "javascript", "typescript", "scala", "r", "go", "rust",
    "c++", "c#", "matlab", "bash", "excel", "vba", "sas", "spss", "stata",
    "pytorch", "tensorflow", "keras", "scikit-learn", "xgboost", "lightgbm",
    "pandas", "numpy", "spark", "hadoop", "kafka", "airflow", "dbt", "snowflake",
    "databricks", "redshift", "bigquery", "postgres", "mysql", "mongodb", "redis",
    "docker", "kubernetes", "terraform", "aws", "gcp", "azure", "linux", "git",
    "ci/cd", "jenkins", "github actions", "mlflow", "kubeflow", "sagemaker",
    "tableau", "power bi", "looker", "dash", "streamlit", "d3",
    "machine learning", "deep learning", "nlp", "computer vision", "llm",
    "rag", "vector search", "embeddings", "fine-tuning", "prompt engineering",
    "a/b testing", "experimentation", "causal inference", "time series",
    "statistics", "regression", "clustering", "feature engineering",
    "data modeling", "etl", "elt", "data warehouse", "api", "rest", "graphql",
    "microservices", "react", "node", "django", "flask", "fastapi",
    "agile", "scrum", "jira", "figma", "salesforce", "sap", "quickbooks",
)


def _normalize(text: str) -> str:
    low = (text or "").lower()
    for source, target in ALIASES.items():
        low = low.replace(source, target)
    return re.sub(r"[^a-z0-9+#/. ]+", " ", low)


def _present(term: str, haystack: str) -> bool:
    """Literal presence with a light plural allowance."""
    needle = _normalize(term).strip()
    if not needle:
        return False
    pattern = r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])"
    if re.search(pattern, haystack):
        return True
    if needle.endswith("s") and re.search(
            r"(?<![a-z0-9])" + re.escape(needle[:-1]) + r"(?![a-z0-9])", haystack):
        return True
    return bool(re.search(
        r"(?<![a-z0-9])" + re.escape(f"{needle}s") + r"(?![a-z0-9])", haystack))


def _occurrences(term: str, haystack: str) -> int:
    """Boundary-safe count; `R` must not match every r in `required`."""
    needle = _normalize(term).strip()
    if not needle:
        return 0
    return len(re.findall(
        r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])", haystack))


def extract_keywords(job_text: str, skill_requirements: list | None = None,
                     job_title: str = "") -> dict:
    """Posting → weighted keyword sets.

    `skill_requirements` is the structured extraction the fit stage already
    performed. When present it defines the hard skills; the raw posting is still
    swept to count how often each one occurs, because frequency is what the
    guidance says to prioritise.
    """
    normalized = _normalize(job_text)
    hard: dict[str, int] = {}
    structured_soft: dict[str, int] = {}

    for requirement in skill_requirements or []:
        if not isinstance(requirement, dict):
            continue
        skill_type = (requirement.get("skill_type") or "").lower()
        if ((requirement.get("category") or "").lower() == "behavioral"
                or skill_type == "soft_skill"):
            label = (requirement.get("canonical_skill") or "").strip()
            if label:
                structured_soft[label] = (
                    2 if (requirement.get("importance") or "").lower() == "required" else 1)
            continue
        label = (requirement.get("canonical_skill") or "").strip()
        if not label:
            continue
        occurrences = requirement.get("frequency")
        if not isinstance(occurrences, int):
            occurrences = _occurrences(label, normalized)
        # Presence and required/preferred status dominate. Repetition adds at
        # most two points: enough to rank emphasis, never enough for duplicated
        # page chrome or keyword stuffing to take over the score.
        weight = (2 if (requirement.get("importance") or "").lower() == "required" else 1)
        weight += min(2, max(0, occurrences - 1))
        hard[label] = weight

    if not hard:
        for term in HARD_SKILL_LEXICON:
            occurrences = _occurrences(term, normalized)
            if occurrences:
                hard[term] = occurrences

    soft = (structured_soft if skill_requirements else
            {term: _occurrences(term, normalized)
             for term in SOFT_SKILLS if _occurrences(term, normalized)})

    education = ""
    for level, markers in EDUCATION_LEVELS:
        if any(marker in (job_text or "").lower() for marker in markers):
            education = level
            break

    other = [] if skill_requirements else [word for word, count in Counter(
        w for w in normalized.split()
        if len(w) > 4 and w not in {"which", "these", "their", "about", "using"}
    ).most_common(15) if count >= 3]

    return {
        "hard_skills": hard,
        "soft_skills": soft,
        "job_title": (job_title or "").strip(),
        "education": education,
        "other": other[:10],
    }


def match_rate(document_text: str, keywords: dict) -> dict:
    """Score a rendered résumé against extracted posting keywords.

    Returns the overall rate plus the specific missing hard skills, which is the
    actionable part — the repair pass is told exactly which terms to work in
    where the profile honestly supports them.
    """
    haystack = _normalize(document_text)
    detail: dict[str, dict] = {}

    hard = keywords.get("hard_skills") or {}
    hard_total = sum(hard.values()) or 0
    hard_hit = sum(weight for term, weight in hard.items() if _present(term, haystack))
    missing_hard = sorted(
        (term for term in hard if not _present(term, haystack)),
        key=lambda t: -hard.get(t, 0))
    detail["hard_skills"] = {
        "matched": sorted(t for t in hard if _present(t, haystack)),
        "missing": missing_hard,
        "score": (hard_hit / hard_total) if hard_total else 1.0,
    }

    soft = keywords.get("soft_skills") or {}
    soft_total = sum(soft.values()) or 0
    soft_hit = sum(weight for term, weight in soft.items() if _present(term, haystack))
    detail["soft_skills"] = {
        "matched": sorted(t for t in soft if _present(t, haystack)),
        "missing": sorted(t for t in soft if not _present(t, haystack)),
        "score": (soft_hit / soft_total) if soft_total else 1.0,
    }

    title = keywords.get("job_title") or ""
    title_words = [w for w in _normalize(title).split() if len(w) > 2]
    title_score = (sum(1 for w in title_words if w in haystack) / len(title_words)
                   if title_words else 1.0)
    detail["job_title"] = {"target": title, "score": title_score}

    education = keywords.get("education") or ""
    markers = dict(EDUCATION_LEVELS).get(education, ())
    education_score = 1.0 if not education else (
        1.0 if any(_present(m, haystack) for m in markers) else 0.0)
    detail["education"] = {"target": education, "score": education_score}

    other = keywords.get("other") or []
    other_score = (sum(1 for term in other if _present(term, haystack)) / len(other)
                   if other else 1.0)
    detail["other"] = {"score": other_score}

    rate = sum(WEIGHTS[key] * detail[key]["score"] for key in WEIGHTS) * 100.0
    return {
        "rate": round(rate, 1),
        "missing_hard_skills": missing_hard,
        "matched_hard_skills": detail["hard_skills"]["matched"],
        "detail": {k: {kk: (round(vv, 3) if isinstance(vv, float) else vv)
                       for kk, vv in v.items()} for k, v in detail.items()},
    }


def supported_keyword_coverage(document_text: str,
                               skill_requirements: list | None) -> dict:
    """Measure the posting terms the profile can honestly support.

    Career Intelligence labels each structured requirement as strong, partial,
    not_evidenced, or unknown. Strong *and partial* are deliberately eligible:
    partial is the "semi-related" case where the résumé should use the posting's
    exact term while accurately describing the adjacent evidence, rather than
    pretending the candidate has direct mastery.

    Older callers do not carry evidence states. Returning ``available=False``
    preserves the original overall-rate gate for those records.
    """
    eligible: list[str] = []
    seen: set[str] = set()
    for requirement in skill_requirements or []:
        if not isinstance(requirement, dict):
            continue
        if (requirement.get("evidence_state") or "").lower() not in ("strong", "partial"):
            continue
        label = str(requirement.get("canonical_skill") or "").strip()
        key = _normalize(label).strip()
        if label and key and key not in seen:
            seen.add(key)
            eligible.append(label)
    haystack = _normalize(document_text)
    matched = [term for term in eligible if _present(term, haystack)]
    missing = [term for term in eligible if not _present(term, haystack)]
    rate = (100.0 * len(matched) / len(eligible)) if eligible else 0.0
    return {
        "available": bool(eligible),
        "rate": round(rate, 1),
        "eligible": eligible,
        "matched": matched,
        "missing": missing,
        "meets_target": bool(eligible) and not missing,
    }


def keyword_relevance(text: str, keywords: dict) -> int:
    """Weighted literal relevance used by deterministic page compaction."""
    haystack = _normalize(text)
    return sum(
        int(weight)
        for group in ("hard_skills", "soft_skills")
        for term, weight in (keywords.get(group) or {}).items()
        if _present(term, haystack)
    )


def target_for(years_experience: float | None) -> float:
    """Jobscan recommends 75%+; experienced profiles retain the stricter 80% bar."""
    try:
        years = float(years_experience or 0)
    except (TypeError, ValueError):
        years = 0.0
    return TARGETS["experienced"] if years >= 3.0 else TARGETS["entry"]


def score_application(document_text: str, job_text: str,
                      skill_requirements: list | None = None,
                      job_title: str = "",
                      years_experience: float | None = None,
                      supported_document_text: str | None = None) -> dict:
    """One-call convenience wrapper used by the orchestrator."""
    keywords = extract_keywords(job_text, skill_requirements, job_title)
    result = match_rate(document_text, keywords)
    result["target"] = target_for(years_experience)
    supported = supported_keyword_coverage(
        document_text if supported_document_text is None else supported_document_text,
        skill_requirements)
    result["supported"] = supported
    result["meets_target"] = (
        result["rate"] >= result["target"] or supported["meets_target"])
    result["gate_basis"] = (
        "overall_rate" if result["rate"] >= result["target"]
        else "profile_supported_terms" if supported["meets_target"]
        else "below_target")
    return result
