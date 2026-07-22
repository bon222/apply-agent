"""Server 2 (stub) — application tracker over MCP stdio.

Minimal, JSON-file-backed stand-in for the real tracker. It is wired into the
client through the registry exactly like a real server, so the real Server 2 can
replace it later with ZERO client changes. Poor-fit and unreachable jobs are
recorded here (flagged) rather than dropped.

Tools: create_entry, get_entry, list_entries, update_status, get_documents,
update_documents, delete_entry, mark_needs_update, list_stale.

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
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("Tracker")

DB_PATH = os.environ.get("TRACKER_DB") or os.path.join(os.path.dirname(__file__), "..", "tracker_db.json")
DB_PATH = os.path.abspath(DB_PATH)
MAX_VERSIONS = max(1, int(os.environ.get("TRACKER_MAX_VERSIONS", "20")))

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


def _review_ready(entry: dict) -> bool:
    """New drafts explicitly carry review_pass; missing means a legacy record."""
    return (entry.get("documents") or {}).get("review_pass") is not False


def _save(db: dict) -> None:
    tmp = DB_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(db, f, indent=2)
    os.replace(tmp, DB_PATH)


def _public(entry: dict) -> dict:
    """Entry view without the (potentially large/PII) documents blob. Archived
    versions are summarized (metadata only) for the same reason."""
    out = {k: v for k, v in entry.items() if k not in ("documents", "versions")}
    # the dashboard needs to know a draft exists without shipping the whole blob
    docs = entry.get("documents") or {}
    out["has_documents"] = bool(docs.get("resume") or docs.get("draft"))
    if "review_pass" in docs:
        out["review_pass"] = bool(docs.get("review_pass"))
        out["review_quality_score"] = docs.get("review_quality_score")
        out["review_confidence"] = docs.get("review_confidence")
        out["review_attempt_count"] = len(docs.get("review_attempts") or [])
    out["allowed_statuses"] = list(
        DASHBOARD_STATUS_TRANSITIONS.get(entry.get("status"), ()))
    versions = entry.get("versions") or []
    if versions:
        out["versions"] = [{k: v[k] for k in ("at", "profile_version", "note") if k in v}
                           for v in versions]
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
                  reason: str = "") -> dict:
    """Change an entry's status (e.g. mark submitted, interviewing, offer). Each
    change is appended to `status_history` with its `source` ("human", "email",
    …) and an optional `note` (e.g. the email subject that drove it), so an
    auto-applied change is always traceable to what caused it. Direct changes
    must follow the source-specific lifecycle transition map. `contact_domain`,
    if given, is stored for later email matching; `reason` replaces the entry's
    displayed rationale when the workflow has new information."""
    _validate_status(status)
    db = _load()
    entry = db["entries"].get(entry_id)
    if not entry:
        return {"error": f"no entry {entry_id}"}
    _validate_status_transition(entry.get("status"), status, source)
    if status in DOCUMENT_REQUIRED_STATUSES and not _has_documents(entry):
        raise ValueError(f"status {status!r} requires drafted documents")
    if status == "ready_to_submit" and not _review_ready(entry):
        raise ValueError("draft has not cleared the automated review gate")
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
                     reason: str = "") -> dict:
    """Replace an entry's documents (human edit, revise, or refresh). The
    previous documents are archived into the entry's `versions` history first,
    so nothing is lost. Pass `profile_version` when the new documents were
    rebuilt against the current profile — it re-stamps the entry and clears its
    `needs_update` flag; omit it for edits that don't touch profile facts.
    Optional `status`/`score`/`rating`/`reason` let a workflow update the whole
    entry in ONE write (one approval gate, one archived version).
    `status_source` selects the guarded draft/revision/refresh transition map."""
    if status is not None:
        _validate_status(status)
        if status in DOCUMENT_REQUIRED_STATUSES and not _has_documents(
                {"documents": documents or {}}):
            raise ValueError(f"status {status!r} requires drafted documents")
        if status == "ready_to_submit" and not _review_ready(
                {"documents": documents or {}}):
            raise ValueError("draft has not cleared the automated review gate")
    db = _load()
    entry = db["entries"].get(entry_id)
    if not entry:
        return {"error": f"no entry {entry_id}"}
    if status is not None:
        _validate_document_transition(entry.get("status"), status, status_source)
    now = datetime.now(timezone.utc).isoformat()
    if entry.get("documents"):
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


if __name__ == "__main__":
    mcp.run(transport="stdio")
