"""Server 2 (stub) — application tracker over MCP stdio.

Minimal, JSON-file-backed stand-in for the real tracker. It is wired into the
client through the registry exactly like a real server, so the real Server 2 can
replace it later with ZERO client changes. Poor-fit and unreachable jobs are
recorded here (flagged) rather than dropped.

Tools: create_entry, get_entry, list_entries, update_status, get_documents.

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
    """Entry view without the (potentially large/PII) documents blob."""
    return {k: v for k, v in entry.items() if k != "documents"}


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
) -> dict:
    """Record a new application entry (e.g. flagged, ready_to_submit)."""
    db = _load()
    db["seq"] = int(db.get("seq", 0)) + 1
    entry_id = f"app-{db['seq']:04d}"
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
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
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
def update_status(entry_id: str, status: str) -> dict:
    """Change an entry's status (e.g. mark submitted after the human applies)."""
    db = _load()
    entry = db["entries"].get(entry_id)
    if not entry:
        return {"error": f"no entry {entry_id}"}
    entry["status"] = status
    entry["updated_at"] = datetime.now(timezone.utc).isoformat()
    _save(db)
    return _public(entry)


@mcp.tool()
def update_documents(entry_id: str, documents: dict, note: str = "") -> dict:
    """Replace an entry's documents (used when the human edits the draft in the
    UI). An optional `note` records what/why was edited for the audit trail."""
    db = _load()
    entry = db["entries"].get(entry_id)
    if not entry:
        return {"error": f"no entry {entry_id}"}
    entry["documents"] = documents or {}
    if note:
        entry.setdefault("edit_notes", []).append(
            {"note": note, "at": datetime.now(timezone.utc).isoformat()})
    entry["updated_at"] = datetime.now(timezone.utc).isoformat()
    _save(db)
    return _public(entry)


@mcp.tool()
def get_documents(entry_id: str) -> dict:
    """Return the drafted documents (resume/cover letter/review notes) for an entry."""
    entry = _load()["entries"].get(entry_id)
    if not entry:
        return {"error": f"no entry {entry_id}"}
    return {"entry_id": entry_id, "documents": entry.get("documents", {})}


if __name__ == "__main__":
    mcp.run(transport="stdio")
