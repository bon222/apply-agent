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

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("Tracker")

DB_PATH = os.environ.get("TRACKER_DB") or os.path.join(os.path.dirname(__file__), "..", "tracker_db.json")
DB_PATH = os.path.abspath(DB_PATH)

# Application status vocabulary, split by axis:
#  - DRAFT-STAGE: where the draft is before the human sends it.
#  - OUTCOME: what happened after the human submitted (this is the axis the
#    email auto-update drives). `rejected` (draft discarded by the user) is kept
#    distinct from `declined` (employer said no) on purpose.
DRAFT_STATUSES = ("recorded", "shortlisted", "flagged", "pending_review",
                  "ready_to_submit", "rejected")
OUTCOME_STATUSES = ("submitted", "interviewing", "offer", "declined", "ghosted")
KNOWN_STATUSES = DRAFT_STATUSES + OUTCOME_STATUSES


def _load() -> dict:
    try:
        with open(DB_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"seq": 0, "entries": {}}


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
    db = _load()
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
                  note: str = "", contact_domain: str = "") -> dict:
    """Change an entry's status (e.g. mark submitted, interviewing, offer). Each
    change is appended to `status_history` with its `source` ("human", "email",
    …) and an optional `note` (e.g. the email subject that drove it), so an
    auto-applied change is always traceable to what caused it. `contact_domain`,
    if given, is stored for later email matching."""
    db = _load()
    entry = db["entries"].get(entry_id)
    if not entry:
        return {"error": f"no entry {entry_id}"}
    now = datetime.now(timezone.utc).isoformat()
    prev = entry.get("status")
    if status != prev:
        entry.setdefault("status_history", []).append(
            {"from": prev, "to": status, "at": now, "source": source, "note": note})
    entry["status"] = status
    if contact_domain:
        entry["contact_domain"] = contact_domain
    entry["updated_at"] = now
    _save(db)
    return _public(entry)


@mcp.tool()
def update_documents(entry_id: str, documents: dict, note: str = "",
                     profile_version: Optional[int] = None,
                     status: Optional[str] = None,
                     score: Optional[float] = None,
                     rating: str = "") -> dict:
    """Replace an entry's documents (human edit, revise, or refresh). The
    previous documents are archived into the entry's `versions` history first,
    so nothing is lost. Pass `profile_version` when the new documents were
    rebuilt against the current profile — it re-stamps the entry and clears its
    `needs_update` flag; omit it for edits that don't touch profile facts.
    Optional `status`/`score`/`rating` let a refresh update the whole entry in
    ONE write (one approval gate, one archived version)."""
    db = _load()
    entry = db["entries"].get(entry_id)
    if not entry:
        return {"error": f"no entry {entry_id}"}
    now = datetime.now(timezone.utc).isoformat()
    if entry.get("documents"):
        entry.setdefault("versions", []).append({
            "at": now,
            "profile_version": entry.get("profile_version"),
            "note": note or "replaced",
            "documents": entry["documents"],
        })
    entry["documents"] = documents or {}
    if profile_version is not None:
        entry["profile_version"] = profile_version
        entry["needs_update"] = False
    if status is not None:
        if status != entry.get("status"):
            entry.setdefault("status_history", []).append(
                {"from": entry.get("status"), "to": status, "at": now,
                 "source": "refresh", "note": note})
        entry["status"] = status
    if score is not None:
        entry["score"] = score
    if rating:
        entry["rating"] = rating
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
        if entry_ids is None and not entry.get("documents"):
            continue
        entry["needs_update"] = True
        entry["updated_at"] = datetime.now(timezone.utc).isoformat()
        targets.append(eid)
    _save(db)
    return {"flagged": targets, "count": len(targets)}


@mcp.tool()
def list_stale() -> dict:
    """List entries whose drafts were flagged as stale (needs_update=true)."""
    entries = [e for e in _load()["entries"].values() if e.get("needs_update")]
    return {"count": len(entries), "entries": [_public(e) for e in entries]}


if __name__ == "__main__":
    mcp.run(transport="stdio")
