"""Server 2 (stub) — application tracker over MCP stdio.

Minimal, JSON-file-backed stand-in for the real tracker. It is wired into the
client through the registry exactly like a real server, so the real Server 2 can
replace it later with ZERO client changes. Poor-fit and unreachable jobs are
recorded here (flagged) rather than dropped.

Tools: create_entry, get_entry, list_entries, update_status, get_documents,
update_documents, delete_entry, mark_needs_update, list_stale, plus bounded
Career Intelligence analysis, aggregation, and interview-preparation cache tools.

Draft versioning: every `update_documents` archives the previous documents blob
into the entry's `versions` list (timestamp + the profile version it was built
from + a note), so a draft can be diffed/rolled back. Entries record which
`profile_version` their current draft used; when the candidate profile changes,
the client calls `mark_needs_update` to FLAG drafted entries as stale rather
than regenerating them immediately — refresh happens lazily (individually) or
in an explicit bulk pass.

Runs over stdio — never print to stdout (it would corrupt the MCP stream).
"""
import json
import os
import re
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("Tracker")

DB_PATH = os.environ.get("TRACKER_DB") or os.path.join(os.path.dirname(__file__), "..", "tracker_db.json")
DB_PATH = os.path.abspath(DB_PATH)
MAX_VERSIONS = max(1, int(os.environ.get("TRACKER_MAX_VERSIONS", "20")))
SKILL_ANALYSIS_SCHEMA_VERSION = 2
MAX_SKILL_OBSERVATIONS = 16
MAX_SKILL_LABEL = 80
MAX_CANONICAL_KEY = 80
MAX_ROLE_FAMILY = 100
MAX_REQUIREMENT_TEXT = 280
MAX_EVIDENCE_EXCERPT = 320
MAX_ASSESSMENT_REASON = 320
MAX_INTERVIEW_PREP = 14000
ANALYSIS_STATUSES = ("ready", "unavailable", "failed")
EXTRACTORS = ("hybrid_llm_v2", "deterministic_v2", "legacy_scorer_fallback",
              "structured_llm", "scorer_fallback")
IMPORTANCE_VALUES = ("required", "preferred")
CATEGORY_VALUES = ("technical", "behavioral")
SKILL_TYPE_VALUES = ("hard_skill", "tool", "methodology", "domain_knowledge", "soft_skill")
SOURCE_SECTION_VALUES = ("required", "preferred", "responsibilities", "summary", "other")
EVIDENCE_STATES = ("strong", "partial", "not_evidenced", "unknown")

# Application status vocabulary, split by axis:
#  - DRAFT-STAGE: where the draft is before the human sends it.
#  - OUTCOME: what happened after the human submitted (this is the axis the
#    email auto-update drives). `rejected` (draft discarded by the user) is kept
#    distinct from `declined` (employer said no) on purpose.
DRAFT_STATUSES = ("recorded", "shortlisted", "flagged", "pending_review",
                  "ready_to_submit", "rejected")
OUTCOME_STATUSES = ("submitted", "interviewing", "offer", "declined", "ghosted")
KNOWN_STATUSES = DRAFT_STATUSES + OUTCOME_STATUSES
CREATABLE_STATUSES = ("recorded", "shortlisted", "flagged",
                      "pending_review", "ready_to_submit")
DOCUMENT_REQUIRED_STATUSES = ("pending_review", "ready_to_submit", "submitted")

# Status changes are state transitions, not arbitrary labels. Human transitions
# include the explicit detail-view actions (Approve / Reject / Mark submitted),
# while the smaller dashboard map is what the inline control may expose. Draft
# generation and document refreshes have their own guarded paths below.
HUMAN_STATUS_TRANSITIONS = {
    "flagged": ("shortlisted",),
    "pending_review": ("ready_to_submit", "rejected"),
    "ready_to_submit": ("submitted", "rejected"),
    "rejected": ("pending_review",),
    "submitted": ("interviewing", "offer", "declined", "ghosted"),
    "interviewing": ("offer", "declined", "ghosted"),
}
DASHBOARD_STATUS_TRANSITIONS = {
    "ready_to_submit": ("submitted",),
    "submitted": ("interviewing", "offer", "declined", "ghosted"),
    "interviewing": ("offer", "declined", "ghosted"),
}
EMAIL_STATUS_TRANSITIONS = {
    "submitted": ("interviewing", "offer", "declined"),
    "interviewing": ("offer", "declined"),
}
REFRESHABLE_STATUSES = ("pending_review", "ready_to_submit")


def _load() -> dict:
    try:
        with open(DB_PATH, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"seq": 0, "entries": {}}
    except json.JSONDecodeError as e:
        raise RuntimeError(f"tracker database is corrupt; refusing to overwrite {DB_PATH}") from e


def _validate_status(status: str) -> None:
    if status not in KNOWN_STATUSES:
        raise ValueError(f"unknown status {status!r}; expected one of {', '.join(KNOWN_STATUSES)}")


def _canonical_job_url(url: str) -> str:
    parsed = urlsplit((url or "").strip())
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ValueError("job_url must be an absolute http:// or https:// URL")
    if parsed.username or parsed.password:
        raise ValueError("job_url credentials are not allowed")
    host = parsed.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    port = parsed.port
    if port and not ((parsed.scheme.lower() == "http" and port == 80)
                     or (parsed.scheme.lower() == "https" and port == 443)):
        host = f"{host}:{port}"
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/")
    return urlunsplit((parsed.scheme.lower(), host, path, parsed.query, ""))


def _validate_job_url(url: str) -> None:
    _canonical_job_url(url)


def _validate_status_transition(current: str, target: str, source: str) -> None:
    """Validate direct status-only writes. Document-producing workflows are
    checked separately by `_validate_document_transition`."""
    if current == target:
        return
    transitions = {
        "human": HUMAN_STATUS_TRANSITIONS,
        "email": EMAIL_STATUS_TRANSITIONS,
    }.get(source)
    if transitions is None:
        raise ValueError(f"unknown status transition source {source!r}")
    allowed = transitions.get(current, ())
    if target not in allowed:
        choices = ", ".join(allowed) or "none"
        raise ValueError(
            f"invalid {source} status transition {current!r} -> {target!r}; allowed: {choices}")


def _validate_document_transition(current: str, target: str, source: str) -> None:
    if current == target:
        return
    allowed = {
        "draft": {"shortlisted": ("pending_review", "flagged")},
        "revision": {
            "pending_review": ("pending_review",),
            "ready_to_submit": ("pending_review",),
        },
        "refresh": {
            "pending_review": ("pending_review", "ready_to_submit"),
            "ready_to_submit": ("pending_review", "ready_to_submit"),
        },
    }.get(source)
    if allowed is None:
        raise ValueError(f"unknown document transition source {source!r}")
    choices = allowed.get(current, ())
    if target not in choices:
        expected = ", ".join(choices) or "none"
        raise ValueError(
            f"invalid {source} document transition {current!r} -> {target!r}; allowed: {expected}")


def _has_documents(entry: dict) -> bool:
    docs = entry.get("documents") or {}
    return bool(docs.get("resume") or docs.get("draft"))


def _review_ready(entry: dict, *, allow_override: bool = False) -> bool:
    """New drafts explicitly carry review_pass; missing means a legacy record."""
    docs = entry.get("documents") or {}
    return (
        docs.get("review_pass") is not False
        or (allow_override and bool(docs.get("human_override")))
    )


def _override_safe(entry: dict) -> bool:
    """Humans may override opinion/ATS gates, never deterministic safety gates."""
    docs = entry.get("documents") or {}
    page_fit = docs.get("page_fit") or {}
    return bool(
        docs.get("spec")
        and int(docs.get("blocking_count") or 0) == 0
        and page_fit.get("fits") is True
    )


def _save(db: dict) -> None:
    tmp = DB_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(db, f, indent=2)
    os.replace(tmp, DB_PATH)


def _bounded_string(value, field: str, limit: int, *, required: bool = False) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if required and not text:
        raise ValueError(f"{field} is required")
    if len(text) > limit:
        raise ValueError(f"{field} exceeds {limit} characters")
    return text


def _bounded_number(value, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field} must be numeric") from error
    if not 0.0 <= number <= 1.0:
        raise ValueError(f"{field} must be between 0 and 1")
    return round(number, 3)


def _validate_skill_analysis(value: dict) -> dict:
    """Validate and normalize the complete top-level skill analysis atomically."""
    if not isinstance(value, dict):
        raise ValueError("skill_analysis must be an object")
    status = _bounded_string(value.get("status"), "skill_analysis.status", 20, required=True)
    if status not in ANALYSIS_STATUSES:
        raise ValueError(f"unknown skill analysis status {status!r}")
    extractor = _bounded_string(
        value.get("extractor") or "deterministic_v2", "skill_analysis.extractor", 30)
    if extractor not in EXTRACTORS:
        raise ValueError(f"unknown skill analysis extractor {extractor!r}")
    observations = value.get("observations") or []
    if not isinstance(observations, list):
        raise ValueError("skill_analysis.observations must be a list")
    if len(observations) > MAX_SKILL_OBSERVATIONS:
        raise ValueError(f"at most {MAX_SKILL_OBSERVATIONS} skill observations are allowed")

    collapsed = {}
    for index, raw in enumerate(observations):
        if not isinstance(raw, dict):
            raise ValueError(f"skill_analysis.observations[{index}] must be an object")
        prefix = f"skill_analysis.observations[{index}]"
        importance = _bounded_string(raw.get("importance"), f"{prefix}.importance", 16)
        category = _bounded_string(raw.get("category"), f"{prefix}.category", 16)
        skill_type = _bounded_string(raw.get("skill_type") or (
            "soft_skill" if category == "behavioral" else "hard_skill"),
            f"{prefix}.skill_type", 24)
        source_section = _bounded_string(raw.get("source_section") or "other",
                                         f"{prefix}.source_section", 24)
        evidence_state = _bounded_string(
            raw.get("evidence_state"), f"{prefix}.evidence_state", 24)
        if importance not in IMPORTANCE_VALUES:
            raise ValueError(f"{prefix}.importance has an unknown value")
        if category not in CATEGORY_VALUES:
            raise ValueError(f"{prefix}.category has an unknown value")
        if skill_type not in SKILL_TYPE_VALUES:
            raise ValueError(f"{prefix}.skill_type has an unknown value")
        if (skill_type == "soft_skill") != (category == "behavioral"):
            raise ValueError(f"{prefix}.category and skill_type are inconsistent")
        if source_section not in SOURCE_SECTION_VALUES:
            raise ValueError(f"{prefix}.source_section has an unknown value")
        try:
            frequency = int(raw.get("frequency", 1))
        except (TypeError, ValueError) as error:
            raise ValueError(f"{prefix}.frequency must be an integer") from error
        if not 1 <= frequency <= 5:
            raise ValueError(f"{prefix}.frequency must be between 1 and 5")
        if evidence_state not in EVIDENCE_STATES:
            raise ValueError(f"{prefix}.evidence_state has an unknown value")
        key = _bounded_string(
            raw.get("canonical_key"), f"{prefix}.canonical_key",
            MAX_CANONICAL_KEY, required=True).lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9 +./#-]*", key):
            raise ValueError(f"{prefix}.canonical_key contains unsupported characters")
        item = {
            "canonical_skill": _bounded_string(
                raw.get("canonical_skill"), f"{prefix}.canonical_skill",
                MAX_SKILL_LABEL, required=True),
            "canonical_key": key,
            "raw_requirement": _bounded_string(
                raw.get("raw_requirement"), f"{prefix}.raw_requirement",
                MAX_REQUIREMENT_TEXT, required=True),
            "importance": importance,
            "category": category,
            "skill_type": skill_type,
            "source_section": source_section,
            "frequency": frequency,
            "extraction_confidence": _bounded_number(
                raw.get("extraction_confidence"), f"{prefix}.extraction_confidence"),
            "evidence_state": evidence_state,
            "evidence_score": _bounded_number(
                raw.get("evidence_score"), f"{prefix}.evidence_score"),
            "evidence_excerpt": _bounded_string(
                raw.get("evidence_excerpt"), f"{prefix}.evidence_excerpt",
                MAX_EVIDENCE_EXCERPT),
            "assessment_reason": _bounded_string(
                raw.get("assessment_reason"), f"{prefix}.assessment_reason",
                MAX_ASSESSMENT_REASON),
        }
        existing = collapsed.get(key)
        if (existing is None
                or (existing["importance"] == "preferred" and importance == "required")
                or (existing["importance"] == importance
                    and item["extraction_confidence"] > existing["extraction_confidence"])):
            collapsed[key] = item

    ordered = sorted(
        collapsed.values(),
        key=lambda item: (item["importance"] != "required", item["canonical_key"]),
    )
    summary = {state: 0 for state in EVIDENCE_STATES}
    for item in ordered:
        summary[item["evidence_state"]] += 1
    version = value.get("evidence_profile_version")
    if version is not None:
        if isinstance(version, bool):
            raise ValueError("skill_analysis.evidence_profile_version must be an integer")
        try:
            version = int(version)
        except (TypeError, ValueError) as error:
            raise ValueError(
                "skill_analysis.evidence_profile_version must be an integer") from error
        if version < 1:
            raise ValueError("skill_analysis.evidence_profile_version must be positive")
    return {
        "schema_version": SKILL_ANALYSIS_SCHEMA_VERSION,
        "status": status,
        "analyzed_at": _bounded_string(
            value.get("analyzed_at") or datetime.now(timezone.utc).isoformat(),
            "skill_analysis.analyzed_at", 64, required=True),
        "extractor": extractor,
        "role_family": _bounded_string(
            value.get("role_family"), "skill_analysis.role_family", MAX_ROLE_FAMILY),
        "evidence_profile_version": version,
        "observations": ordered,
        "summary": summary,
    }


def _validate_interview_prep(value: dict) -> dict:
    if not isinstance(value, dict):
        raise ValueError("interview_prep must be an object")
    content = str(value.get("content") or "").strip()
    if not content:
        raise ValueError("interview_prep.content is required")
    if len(content) > MAX_INTERVIEW_PREP:
        raise ValueError(f"interview_prep.content exceeds {MAX_INTERVIEW_PREP} characters")
    try:
        profile_version = int(value.get("evidence_profile_version"))
        schema_version = int(value.get("skill_analysis_schema_version"))
    except (TypeError, ValueError) as error:
        raise ValueError("interview prep versions must be integers") from error
    if profile_version < 1 or schema_version != SKILL_ANALYSIS_SCHEMA_VERSION:
        raise ValueError("interview prep versions are invalid")
    return {
        "generated_at": _bounded_string(
            value.get("generated_at") or datetime.now(timezone.utc).isoformat(),
            "interview_prep.generated_at", 64, required=True),
        "evidence_profile_version": profile_version,
        "skill_analysis_schema_version": schema_version,
        "prompt_version": _bounded_string(
            value.get("prompt_version"), "interview_prep.prompt_version", 40, required=True),
        "content": content,
    }


def _public(entry: dict) -> dict:
    """Entry view without the (potentially large/PII) documents blob. Archived
    versions are summarized (metadata only) for the same reason."""
    out = {k: v for k, v in entry.items()
           if k not in ("documents", "versions", "skill_analysis", "interview_prep")}
    # the dashboard needs to know a draft exists without shipping the whole blob
    docs = entry.get("documents") or {}
    out["has_documents"] = bool(docs.get("resume") or docs.get("draft"))
    if "review_pass" in docs:
        out["review_pass"] = bool(docs.get("review_pass"))
        out["review_quality_score"] = docs.get("review_quality_score")
        out["review_confidence"] = docs.get("review_confidence")
        out["review_attempt_count"] = len(docs.get("review_attempts") or [])
    override = docs.get("human_override") or {}
    out["human_override"] = bool(override)
    out["human_override_at"] = override.get("at") if isinstance(override, dict) else None
    out["allowed_statuses"] = list(
        DASHBOARD_STATUS_TRANSITIONS.get(entry.get("status"), ()))
    versions = entry.get("versions") or []
    if versions:
        out["versions"] = [{k: v[k] for k in ("at", "profile_version", "note") if k in v}
                           for v in versions]
    analysis = entry.get("skill_analysis")
    out["has_skill_analysis"] = bool(analysis)
    out["skill_analysis_status"] = analysis.get("status") if analysis else None
    out["skill_analysis_profile_version"] = (
        analysis.get("evidence_profile_version") if analysis else None)
    out["skill_analysis_schema_version"] = analysis.get("schema_version") if analysis else None
    out["skill_analysis_summary"] = dict(analysis.get("summary") or {}) if analysis else {}
    out["role_family"] = analysis.get("role_family", "") if analysis else ""
    prep = entry.get("interview_prep")
    out["has_interview_prep"] = bool(prep)
    out["interview_prep_profile_version"] = (
        prep.get("evidence_profile_version") if prep else None)
    return out


@mcp.tool()
def create_entry(
    job_url: str,
    status: str = "recorded",
    score: Optional[float] = None,
    rating: str = "",
    reason: str = "",
    documents: Optional[dict] = None,
    company: str = "",
    position: str = "",
    profile_version: Optional[int] = None,
    contact_domain: str = "",
    skill_analysis: Optional[dict] = None,
) -> dict:
    """Record a new application entry (e.g. flagged, shortlisted, ready_to_submit).
    `profile_version` records which candidate-profile version the documents were
    built from, so the client can tell when a draft goes stale. `contact_domain`
    (e.g. "google.com") is what the email auto-update matches inbound mail against."""
    _validate_job_url(job_url)
    _validate_status(status)
    if status not in CREATABLE_STATUSES:
        raise ValueError(
            f"status {status!r} cannot be an initial status; expected one of "
            f"{', '.join(CREATABLE_STATUSES)}")
    if status in DOCUMENT_REQUIRED_STATUSES and not _has_documents(
            {"documents": documents or {}}):
        raise ValueError(f"status {status!r} requires drafted documents")
    if status == "ready_to_submit" and not _review_ready(
            {"documents": documents or {}}):
        raise ValueError("draft has not cleared the automated review gate")
    validated_analysis = (
        _validate_skill_analysis(skill_analysis) if skill_analysis is not None else None)
    db = _load()
    url_key = _canonical_job_url(job_url)
    for existing in db.get("entries", {}).values():
        try:
            duplicate = _canonical_job_url(existing.get("job_url", "")) == url_key
        except ValueError:
            duplicate = False
        if duplicate:
            raise ValueError(
                f"job URL is already tracked as {existing.get('entry_id')} "
                f"({existing.get('status')})")
    db["seq"] = int(db.get("seq", 0)) + 1
    entry_id = f"app-{db['seq']:04d}"
    now = datetime.now(timezone.utc).isoformat()
    entry = {
        "entry_id": entry_id,
        "job_url": job_url,
        "company": company,
        "position": position,
        "status": status,
        "score": score,
        "rating": rating,
        "reason": reason,
        "documents": documents or {},
        "profile_version": profile_version,
        "needs_update": False,
        "contact_domain": contact_domain,
        "skill_analysis": validated_analysis,
        "interview_prep": None,
        "versions": [],
        "status_history": [{"from": None, "to": status, "at": now, "source": "created"}],
        "created_at": now,
        "updated_at": now,
    }
    db["entries"][entry_id] = entry
    _save(db)
    return _public(entry)


@mcp.tool()
def delete_entry(entry_id: str) -> dict:
    """Permanently remove an application entry from the tracker."""
    db = _load()
    if entry_id not in db["entries"]:
        return {"error": f"no entry {entry_id}"}
    db["entries"].pop(entry_id)
    _save(db)
    return {"deleted": entry_id}


@mcp.tool()
def get_entry(entry_id: str) -> dict:
    """Fetch one entry (without documents)."""
    entry = _load()["entries"].get(entry_id)
    if not entry:
        return {"error": f"no entry {entry_id}"}
    return _public(entry)


@mcp.tool()
def list_entries() -> dict:
    """List all entries (without documents), newest last."""
    entries = list(_load()["entries"].values())
    return {"count": len(entries), "entries": [_public(e) for e in entries]}


@mcp.tool()
def update_status(entry_id: str, status: str, source: str = "human",
                  note: str = "", contact_domain: str = "",
                  reason: str = "", override_reason: str = "") -> dict:
    """Change an entry's status (e.g. mark submitted, interviewing, offer). Each
    change is appended to `status_history` with its `source` ("human", "email",
    …) and an optional `note` (e.g. the email subject that drove it), so an
    auto-applied change is always traceable to what caused it. Direct changes
    must follow the source-specific lifecycle transition map. `contact_domain`,
    if given, is stored for later email matching; `reason` replaces the entry's
    displayed rationale when the workflow has new information. `override_reason`
    is accepted only for a human move to ready-to-submit when deterministic
    validation and page fit are already clean."""
    _validate_status(status)
    db = _load()
    entry = db["entries"].get(entry_id)
    if not entry:
        return {"error": f"no entry {entry_id}"}
    _validate_status_transition(entry.get("status"), status, source)
    if status in DOCUMENT_REQUIRED_STATUSES and not _has_documents(entry):
        raise ValueError(f"status {status!r} requires drafted documents")
    if status == "ready_to_submit" and not _review_ready(entry, allow_override=True):
        override_reason = _bounded_string(
            override_reason, "override_reason", 500)
        if source != "human" or not override_reason:
            raise ValueError("draft has not cleared the automated review gate")
        if not _override_safe(entry):
            raise ValueError(
                "human override cannot bypass deterministic validation or page-fit failures")
        entry.setdefault("documents", {})["human_override"] = {
            "at": datetime.now(timezone.utc).isoformat(),
            "reason": override_reason,
            "scope": "review_and_ats_only",
        }
        note = f"Human override: {override_reason}"
    now = datetime.now(timezone.utc).isoformat()
    prev = entry.get("status")
    if status != prev:
        entry.setdefault("status_history", []).append(
            {"from": prev, "to": status, "at": now, "source": source, "note": note})
    entry["status"] = status
    if contact_domain:
        entry["contact_domain"] = contact_domain
    if reason:
        entry["reason"] = reason
    entry["updated_at"] = now
    _save(db)
    return _public(entry)


@mcp.tool()
def update_documents(entry_id: str, documents: dict, note: str = "",
                     profile_version: Optional[int] = None,
                     status: Optional[str] = None,
                     score: Optional[float] = None,
                     rating: str = "", status_source: str = "edit",
                     reason: str = "", skill_analysis: Optional[dict] = None) -> dict:
    """Replace an entry's documents (human edit, revise, or refresh). The
    previous documents are archived into the entry's `versions` history first,
    so nothing is lost. Pass `profile_version` when the new documents were
    rebuilt against the current profile — it re-stamps the entry and clears its
    `needs_update` flag; omit it for edits that don't touch profile facts.
    Optional `status`/`score`/`rating`/`reason` let a workflow update the whole
    entry in ONE write (one approval gate, one archived version).
    `status_source` selects the guarded draft/revision/refresh transition map."""
    # Replacing any document invalidates a prior human exception. Only
    # `update_status(..., override_reason=...)` may create that audit record.
    documents = dict(documents or {})
    documents.pop("human_override", None)
    if status is not None:
        _validate_status(status)
        if status in DOCUMENT_REQUIRED_STATUSES and not _has_documents(
                {"documents": documents or {}}):
            raise ValueError(f"status {status!r} requires drafted documents")
        if status == "ready_to_submit" and not _review_ready(
                {"documents": documents or {}}):
            raise ValueError("draft has not cleared the automated review gate")
    validated_analysis = (
        _validate_skill_analysis(skill_analysis) if skill_analysis is not None else None)
    db = _load()
    entry = db["entries"].get(entry_id)
    if not entry:
        return {"error": f"no entry {entry_id}"}
    if status is not None:
        _validate_document_transition(entry.get("status"), status, status_source)
    now = datetime.now(timezone.utc).isoformat()
    if _has_documents(entry):
        versions = entry.setdefault("versions", [])
        versions.append({
            "at": now,
            "profile_version": entry.get("profile_version"),
            "note": note or "replaced",
            "documents": entry["documents"],
        })
        if len(versions) > MAX_VERSIONS:
            del versions[:-MAX_VERSIONS]
    entry["documents"] = documents or {}
    if profile_version is not None:
        entry["profile_version"] = profile_version
        entry["needs_update"] = False
    if status is not None:
        if status != entry.get("status"):
            entry.setdefault("status_history", []).append(
                {"from": entry.get("status"), "to": status, "at": now,
                 "source": status_source, "note": note})
        entry["status"] = status
    if score is not None:
        entry["score"] = score
    if rating:
        entry["rating"] = rating
    if reason:
        entry["reason"] = reason
    if validated_analysis is not None:
        entry["skill_analysis"] = validated_analysis
    if note:
        entry.setdefault("edit_notes", []).append({"note": note, "at": now})
    entry["updated_at"] = now
    _save(db)
    return _public(entry)


@mcp.tool()
def get_documents(entry_id: str, version: Optional[int] = None) -> dict:
    """Return the drafted documents for an entry. By default the CURRENT draft;
    pass `version` (0-based index into the archived history, oldest first) to
    retrieve a previous one."""
    entry = _load()["entries"].get(entry_id)
    if not entry:
        return {"error": f"no entry {entry_id}"}
    if version is None:
        return {"entry_id": entry_id, "documents": entry.get("documents", {})}
    versions = entry.get("versions") or []
    if not 0 <= version < len(versions):
        return {"error": f"no version {version} (entry has {len(versions)})"}
    v = versions[version]
    return {"entry_id": entry_id, "version": version, "at": v.get("at"),
            "profile_version": v.get("profile_version"), "note": v.get("note"),
            "documents": v.get("documents", {})}


@mcp.tool()
def mark_needs_update(entry_ids: Optional[list] = None) -> dict:
    """Flag entries as stale after a candidate-profile change. With no
    `entry_ids`, flags every entry that has drafted documents (flagged/scored
    entries without documents have nothing to go stale). Returns the ids
    flagged. This is deliberately a FLAG, not a regeneration — refresh happens
    later, individually or in an explicit bulk pass."""
    db = _load()
    targets = []
    for eid, entry in db["entries"].items():
        if entry_ids is not None and eid not in entry_ids:
            continue
        if entry_ids is None and (
                not entry.get("documents") or entry.get("status") not in REFRESHABLE_STATUSES):
            continue
        entry["needs_update"] = True
        entry["updated_at"] = datetime.now(timezone.utc).isoformat()
        targets.append(eid)
    _save(db)
    return {"flagged": targets, "count": len(targets)}


@mcp.tool()
def list_stale() -> dict:
    """List entries whose drafts were flagged as stale (needs_update=true)."""
    entries = [e for e in _load()["entries"].values()
               if e.get("needs_update") and e.get("status") in REFRESHABLE_STATUSES]
    return {"count": len(entries), "entries": [_public(e) for e in entries]}


@mcp.tool()
def update_skill_analysis(entry_id: str, skill_analysis: dict) -> dict:
    """Replace one validated skill analysis without touching drafts or status."""
    normalized = _validate_skill_analysis(skill_analysis)
    db = _load()
    entry = db["entries"].get(entry_id)
    if not entry:
        return {"error": f"no entry {entry_id}"}
    entry["skill_analysis"] = normalized
    entry["updated_at"] = datetime.now(timezone.utc).isoformat()
    _save(db)
    return _public(entry)


@mcp.tool()
def get_skill_analysis(entry_id: str) -> dict:
    """Return the full bounded analysis and current preparation cache for one entry."""
    entry = _load()["entries"].get(entry_id)
    if not entry:
        return {"error": f"no entry {entry_id}"}
    return {
        "entry_id": entry_id,
        "skill_analysis": entry.get("skill_analysis"),
        "interview_prep": entry.get("interview_prep"),
    }


def _recency_weight(value: str) -> float:
    try:
        seen = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if seen.tzinfo is None:
            seen = seen.replace(tzinfo=timezone.utc)
        days = max(0, (datetime.now(timezone.utc) - seen).days)
    except (TypeError, ValueError):
        return 0.5
    return 1.0 if days <= 90 else 0.75 if days <= 180 else 0.5


@mcp.tool()
def get_skill_patterns(role_family: str = "") -> dict:
    """Deterministically aggregate current stored analyses; no LLM-derived counts."""
    requested = re.sub(r"\s+", " ", str(role_family or "")).strip()
    if len(requested) > MAX_ROLE_FAMILY:
        raise ValueError(f"role_family exceeds {MAX_ROLE_FAMILY} characters")
    entries = list(_load()["entries"].values())
    analyses = [e.get("skill_analysis") for e in entries
                if e.get("skill_analysis")
                and e["skill_analysis"].get("schema_version") == SKILL_ANALYSIS_SCHEMA_VERSION]
    families = sorted({a.get("role_family") for a in analyses if a.get("role_family")})
    selected = []
    pending_count = 0
    for entry in entries:
        analysis = entry.get("skill_analysis")
        if (not analysis
                or analysis.get("schema_version") != SKILL_ANALYSIS_SCHEMA_VERSION):
            pending_count += 1
            continue
        if requested and analysis.get("role_family") != requested:
            continue
        selected.append((entry, analysis))

    skills = {}
    for entry, analysis in selected:
        if analysis.get("status") != "ready":
            continue
        seen_at = entry.get("created_at") or analysis.get("analyzed_at") \
            or entry.get("updated_at") or ""
        for obs in analysis.get("observations") or []:
            key = obs["canonical_key"]
            item = skills.setdefault(key, {
                "canonical_skill": obs["canonical_skill"],
                "canonical_key": key,
                "category": obs["category"],
                "skill_type": obs.get("skill_type") or (
                    "soft_skill" if obs["category"] == "behavioral" else "hard_skill"),
                "application_count": 0,
                "required_count": 0,
                "preferred_count": 0,
                "strong_count": 0,
                "partial_count": 0,
                "not_evidenced_count": 0,
                "unknown_count": 0,
                "last_seen": seen_at,
                "priority": 0.0,
                "contributing_applications": [],
            })
            item["application_count"] += 1
            item[f"{obs['importance']}_count"] += 1
            item[f"{obs['evidence_state']}_count"] += 1
            item["last_seen"] = max(item["last_seen"] or "", seen_at or "")
            importance_weight = 2.0 if obs["importance"] == "required" else 1.0
            gap_weight = {"not_evidenced": 1.0, "partial": 0.5}.get(
                obs["evidence_state"], 0.0)
            item["priority"] += importance_weight * gap_weight * _recency_weight(seen_at)
            item["contributing_applications"].append({
                "entry_id": entry.get("entry_id"),
                "company": entry.get("company", ""),
                "position": entry.get("position", ""),
                "status": entry.get("status"),
                "importance": obs["importance"],
                "evidence_state": obs["evidence_state"],
                "raw_requirement": obs["raw_requirement"],
            })

    all_skills = sorted(
        skills.values(),
        key=lambda item: (-item["application_count"], -item["required_count"],
                          item["canonical_key"]),
    )
    for item in all_skills:
        item["priority"] = round(item["priority"], 3)
        item["contributing_applications"].sort(key=lambda app: app["entry_id"] or "")
    top_strengths = sorted(
        (item for item in all_skills if item["strong_count"]),
        key=lambda item: (-item["strong_count"], -item["required_count"],
                          item["canonical_key"]),
    )[:8]
    recurring_gaps = sorted(
        (item for item in all_skills
         if item["partial_count"] + item["not_evidenced_count"] >= 2),
        key=lambda item: (-item["priority"], -item["required_count"],
                          -item["application_count"], item["canonical_key"]),
    )
    focus = recurring_gaps[0] if recurring_gaps else None
    recommended_focus = None
    if focus:
        recommended_focus = {
            **focus,
            "explanation": (
                f"{focus['canonical_skill']} appeared in {focus['application_count']} tracked "
                f"application(s), including {focus['required_count']} required occurrence(s). "
                f"Stored profile evidence was partial in {focus['partial_count']} and not "
                f"evidenced in {focus['not_evidenced_count']}."
            ),
        }
    return {
        "role_family": requested,
        "available_role_families": families,
        "analyzed_count": sum(1 for _entry, analysis in selected
                              if analysis.get("status") == "ready"),
        "pending_count": pending_count,
        "top_strengths": top_strengths,
        "recurring_gaps": recurring_gaps,
        "recommended_focus": recommended_focus,
        "all_skills": all_skills,
    }


@mcp.tool()
def update_interview_prep(entry_id: str, interview_prep: dict) -> dict:
    """Cache the current grounded interview brief; validation happens before mutation."""
    normalized = _validate_interview_prep(interview_prep)
    db = _load()
    entry = db["entries"].get(entry_id)
    if not entry:
        return {"error": f"no entry {entry_id}"}
    if not entry.get("skill_analysis"):
        raise ValueError("skill analysis is required before interview preparation")
    entry["interview_prep"] = normalized
    entry["updated_at"] = datetime.now(timezone.utc).isoformat()
    _save(db)
    return {"entry_id": entry_id, "interview_prep": normalized}


@mcp.tool()
def get_interview_prep(entry_id: str) -> dict:
    entry = _load()["entries"].get(entry_id)
    if not entry:
        return {"error": f"no entry {entry_id}"}
    return {"entry_id": entry_id, "interview_prep": entry.get("interview_prep")}


if __name__ == "__main__":
    mcp.run(transport="stdio")
