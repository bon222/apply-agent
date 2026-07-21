"""Optional web GUI for ApplyAgent (additive layer over the shared client core).

Reuses the SAME config, MCP connections, agents, and orchestrator as the CLI.
The human-in-the-loop gate is relocated here to explicit Approve / Reject / Revise
actions (status transitions) instead of a console y/N — so you review the actual
rendered document before deciding. "Revise" is a natural-language edit: an agent
regenerates the application from your request (reusing stored job text + evidence).
Every action still routes through the audit log and the tracker MCP server.

Run:  uv run python -m web.server   →  http://127.0.0.1:8765
"""
from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import markdown as md
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from config import load_config
from app.agents import build_agents
from app.approvals import ApprovalGate
from app.llm import LLMClient
from app.logging_conf import AuditLogger
from app.mcp_manager import MCPManager
from app.orchestrator import Orchestrator, split_documents

STATIC_DIR = Path(__file__).resolve().parent / "static"
_MD_EXT = ["extra", "sane_lists"]

# in-memory registry of in-flight /apply runs: run_id -> progress dict
RUNS: dict[str, dict] = {}


class _State:
    cfg = manager = orch = tracker = profile = email = None


state = _State()


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = load_config()
    logger = AuditLogger(cfg.log_file)
    # The deliberate Approve/Edit/Reject clicks are the human gate here (and are
    # logged), so tool writes issued by the pipeline are auto-allowed.
    approvals = ApprovalGate(cfg.write_prefixes, cfg.read_prefixes, auto_approve=True)
    llm = LLMClient(cfg.llm_base_url, cfg.llm_api_key, cfg.llm_model)
    await asyncio.to_thread(llm.preflight)  # fail fast if the LLM endpoint is down

    manager = MCPManager(cfg.registry, cfg.root)
    await manager.__aenter__()
    try:
        await manager.connect_and_verify()  # live check every enabled server
        await manager.aggregate_tools()
        agents = build_agents(cfg, manager, llm, approvals, logger)
        state.cfg = cfg
        state.manager = manager
        state.tracker = agents["tracker"]
        state.profile = agents["profile"]
        state.email = agents.get("email")
        state.orch = Orchestrator(cfg, manager, agents, llm, logger)
        yield
    finally:
        await manager.__aexit__(None, None, None)


app = FastAPI(title="ApplyAgent", lifespan=lifespan)


# --- request bodies ----------------------------------------------------------
class ApplyReq(BaseModel):
    url: str


class ReviseReq(BaseModel):
    instruction: str


class ProfileReq(BaseModel):
    profile: dict


class ScreenReq(BaseModel):
    urls: list[str]


class StatusReq(BaseModel):
    status: str


# --- profile (structured KB editing via the profile agent) ---------------------
@app.get("/api/profile")
async def api_profile_get():
    data = await state.profile.call("profile_get_profile", {})
    if not isinstance(data, dict):
        raise HTTPException(500, "unexpected profile response")
    if data.get("error"):
        raise HTTPException(500, data["error"])
    return data


@app.put("/api/profile")
async def api_profile_put(req: ProfileReq):
    # A WRITE: routed through the profile agent so the approval policy and audit
    # log apply. The deliberate Save click in the UI is the human decision point.
    res = await state.profile.call(
        "profile_update_profile", {"profile": req.profile},
        summary="Save profile (replaces the document and re-embeds the KB)")
    if isinstance(res, dict) and res.get("errors"):
        raise HTTPException(422, "; ".join(res["errors"]))
    if isinstance(res, dict) and res.get("error"):
        raise HTTPException(500, res["error"])
    # The profile changed → existing drafts were built from old facts. FLAG them
    # stale (no regeneration here — refresh is lazy or an explicit bulk action).
    if isinstance(res, dict) and res.get("saved"):
        stale = await state.orch.flag_stale_drafts()
        res["stale_flagged"] = stale.get("flagged", [])
    return res


# --- pipeline (background run + polling) --------------------------------------
async def _run_apply(run_id: str, url: str):
    def on_stage(name: str, message: str = ""):
        RUNS[run_id].update(stage=name, message=message)
    try:
        result = await state.orch.apply_headless(url, on_stage=on_stage)
        RUNS[run_id].update(status="done", stage="done", result=result)
    except Exception as e:  # noqa: BLE001 — surface, don't crash the server
        RUNS[run_id].update(status="error", stage="error", error=str(e))


@app.post("/api/apply")
async def api_apply(req: ApplyReq):
    run_id = uuid.uuid4().hex[:8]
    RUNS[run_id] = {"status": "running", "stage": "queued", "message": "",
                    "result": None, "error": None}
    asyncio.create_task(_run_apply(run_id, req.url))  # long job → poll /api/runs
    return {"run_id": run_id}


async def _run_revise(run_id: str, entry_id: str, instruction: str):
    def on_stage(name: str, message: str = ""):
        RUNS[run_id].update(stage=name, message=message)
    try:
        result = await state.orch.revise_headless(entry_id, instruction, on_stage=on_stage)
        RUNS[run_id].update(status="done", stage="done", result=result)
    except Exception as e:  # noqa: BLE001
        RUNS[run_id].update(status="error", stage="error", error=str(e))


@app.get("/api/runs/{run_id}")
async def api_run(run_id: str):
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(404, "unknown run")
    return run


# --- bulk screening (one isolated sub-agent per posting; no drafts) -----------
# The UI's explicit "Screen" confirmation is the batch approval; like every
# other web write the per-call gate runs auto_approve (see lifespan).
async def _run_screen(run_id: str, urls: list[str]):
    total, done = len(urls), []

    def on_progress(r: dict):
        done.append(r)
        RUNS[run_id].update(message=f"screened {len(done)}/{total}…",
                            partial=list(done))
    try:
        result = await state.orch.screen(urls, on_progress=on_progress)
        RUNS[run_id].update(status="done", stage="done", result=result)
    except Exception as e:  # noqa: BLE001
        RUNS[run_id].update(status="error", stage="error", error=str(e))


@app.post("/api/screen")
async def api_screen(req: ScreenReq):
    urls = [u for u in (u.strip() for u in req.urls) if u]
    if not urls:
        raise HTTPException(422, "no URLs to screen")
    run_id = uuid.uuid4().hex[:8]
    RUNS[run_id] = {"status": "running", "stage": "screening", "message": "",
                    "result": None, "error": None, "partial": []}
    asyncio.create_task(_run_screen(run_id, urls))
    return {"run_id": run_id}


# --- refresh stale drafts (individual + bulk) ---------------------------------
async def _run_refresh(run_id: str, entry_id: str):
    def on_stage(name: str, message: str = ""):
        RUNS[run_id].update(stage=name, message=message)
    try:
        result = await state.orch.refresh_entry(entry_id, on_stage=on_stage)
        RUNS[run_id].update(status="done", stage="done", result=result)
    except Exception as e:  # noqa: BLE001
        RUNS[run_id].update(status="error", stage="error", error=str(e))


@app.post("/api/entries/{entry_id}/refresh")
async def api_refresh(entry_id: str):
    # Rebuild THIS entry's draft against the current profile → pending_review.
    run_id = uuid.uuid4().hex[:8]
    RUNS[run_id] = {"status": "running", "stage": "queued", "message": "",
                    "result": None, "error": None}
    asyncio.create_task(_run_refresh(run_id, entry_id))
    return {"run_id": run_id}


async def _run_refresh_all(run_id: str):
    done = []

    def on_progress(r: dict):
        done.append(r)
        RUNS[run_id].update(message=f"refreshed {len(done)}…", partial=list(done))
    try:
        result = await state.orch.refresh_all_stale(on_progress=on_progress)
        RUNS[run_id].update(status="done", stage="done", result=result)
    except Exception as e:  # noqa: BLE001
        RUNS[run_id].update(status="error", stage="error", error=str(e))


@app.post("/api/email/sync")
async def api_email_sync():
    """Check the inbox and auto-update / propose statuses. The user clicking
    'Check email' is the batch approval; auto-applies run under auto_approve and
    are logged with source=email. Runs in the background → poll /api/runs/{id}."""
    run_id = uuid.uuid4().hex[:8]
    RUNS[run_id] = {"status": "running", "stage": "email", "message": "",
                    "result": None, "error": None}

    async def _run():
        try:
            result = await state.orch.sync_email()
            RUNS[run_id].update(status="done", stage="done", result=result)
        except Exception as e:  # noqa: BLE001
            RUNS[run_id].update(status="error", stage="error", error=str(e))
    asyncio.create_task(_run())
    return {"run_id": run_id}


@app.post("/api/email/dismiss/{message_id}")
async def api_email_dismiss(message_id: str):
    """Dismiss a suggestion: mark the message read so it won't resurface. Routed
    through the email agent so the read/write policy + audit log apply."""
    res = await state.email.call("email_mark_read", {"message_id": message_id})
    if isinstance(res, dict) and res.get("error"):
        raise HTTPException(404, res["error"])
    return res


@app.post("/api/refresh-all")
async def api_refresh_all():
    # The UI's explicit confirmation is the batch approval (mirrors the CLI's
    # approve_batch). All results land as pending_review — never bulk-approved.
    run_id = uuid.uuid4().hex[:8]
    RUNS[run_id] = {"status": "running", "stage": "refreshing", "message": "",
                    "result": None, "error": None, "partial": []}
    asyncio.create_task(_run_refresh_all(run_id))
    return {"run_id": run_id}


# --- entries -----------------------------------------------------------------
@app.get("/api/entries")
async def api_entries():
    data = await state.tracker.call("tracker_list_entries", {})
    return data or {"entries": []}


def _docs_of(documents: dict) -> tuple[str, str, str]:
    """(resume, cover_letter, coverage_notes) — split a legacy combined draft if the
    separate fields aren't stored yet."""
    resume = documents.get("resume") or ""
    cover = documents.get("cover_letter") or ""
    notes = documents.get("coverage_notes") or ""
    if not resume and not cover:
        s = split_documents(documents.get("draft", ""))
        resume, cover, notes = s["resume"], s["cover_letter"], s["coverage_notes"]
    return resume, cover, notes


@app.get("/api/entries/{entry_id}")
async def api_entry(entry_id: str):
    meta = await state.tracker.call("tracker_get_entry", {"entry_id": entry_id})
    if isinstance(meta, dict) and meta.get("error"):
        raise HTTPException(404, meta["error"])
    docs = await state.tracker.call("tracker_get_documents", {"entry_id": entry_id})
    documents = docs.get("documents", {}) if isinstance(docs, dict) else {}
    resume, cover, notes = _docs_of(documents)
    review = documents.get("review_notes", "")
    def html(t):
        return md.markdown(t, extensions=_MD_EXT) if t else ""
    return {
        "entry": meta,
        "resume_html": html(resume),
        "cover_letter_html": html(cover),
        "coverage_notes_html": html(notes),
        "review_html": html(review),
    }


async def _set_status(entry_id: str, status: str, source: str = "human", note: str = ""):
    res = await state.tracker.call(
        "tracker_update_status",
        {"entry_id": entry_id, "status": status, "source": source, "note": note})
    if isinstance(res, dict) and res.get("error"):
        raise HTTPException(404, res["error"])
    return res


# Statuses the dashboard's inline control may set by hand (the email agent adds
# the OUTCOME ones automatically; these are the human-settable superset).
_SETTABLE_STATUSES = {"ready_to_submit", "rejected", "submitted",
                      "interviewing", "offer", "declined", "ghosted"}


@app.post("/api/entries/{entry_id}/status")
async def api_status(entry_id: str, req: StatusReq):
    if req.status not in _SETTABLE_STATUSES:
        raise HTTPException(422, f"status must be one of {sorted(_SETTABLE_STATUSES)}")
    return await _set_status(entry_id, req.status, source="human")


@app.post("/api/entries/{entry_id}/approve")
async def api_approve(entry_id: str):
    return await _set_status(entry_id, "ready_to_submit")


@app.post("/api/entries/{entry_id}/reject")
async def api_reject(entry_id: str):
    return await _set_status(entry_id, "rejected")


@app.post("/api/entries/{entry_id}/submitted")
async def api_submitted(entry_id: str):
    return await _set_status(entry_id, "submitted")


@app.post("/api/entries/{entry_id}/revise")
async def api_revise(entry_id: str, req: ReviseReq):
    # Natural-language edit: an agent redoes the application from the request.
    run_id = uuid.uuid4().hex[:8]
    RUNS[run_id] = {"status": "running", "stage": "queued", "message": "",
                    "result": None, "error": None}
    asyncio.create_task(_run_revise(run_id, entry_id, req.instruction))
    return {"run_id": run_id}


@app.delete("/api/entries/{entry_id}")
async def api_delete(entry_id: str):
    res = await state.tracker.call("tracker_delete_entry", {"entry_id": entry_id})
    if isinstance(res, dict) and res.get("error"):
        raise HTTPException(404, res["error"])
    return res


# --- printable documents (real PDF via the browser's Save-as-PDF) -------------
# Two separate documents, each with print CSS honoring the cv://guidelines ruleset:
# the résumé (one page, Letter, 0.5" margins, Calibri, 14pt all-caps name, 12pt ruled
# section headers, 10pt body) and the cover letter (business-letter format).
@app.get("/api/entries/{entry_id}/print/{doc}", response_class=HTMLResponse)
async def api_print(entry_id: str, doc: str):
    docs = await state.tracker.call("tracker_get_documents", {"entry_id": entry_id})
    documents = docs.get("documents", {}) if isinstance(docs, dict) else {}
    resume, cover, _ = _docs_of(documents)
    if doc == "resume":
        body = md.markdown(resume or "*(no résumé)*", extensions=_MD_EXT)
        return HTMLResponse(_page(f"{entry_id} — Résumé", body, _RESUME_CSS))
    if doc in ("cover_letter", "cover"):
        body = md.markdown(cover or "*(no cover letter)*", extensions=_MD_EXT)
        return HTMLResponse(_page(f"{entry_id} — Cover letter", body, _LETTER_CSS))
    raise HTTPException(404, "doc must be 'resume' or 'cover_letter'")


@app.get("/", response_class=HTMLResponse)
async def index():
    return HTMLResponse((STATIC_DIR / "index.html").read_text(encoding="utf-8"))


_BAR = ('<div class="bar">Use your browser\'s dialog to save as PDF &nbsp;'
        '<button onclick="window.print()">Save as PDF</button></div>'
        '<div style="height:22px"></div>')
_BAR_CSS = """
  .bar { position: fixed; top:0; left:0; right:0; background:#1f6feb; color:#fff;
         font-family: sans-serif; padding:8px 16px; font-size:13px; z-index:9; }
  .bar button { background:#fff; color:#1f6feb; border:0; border-radius:6px;
                padding:4px 12px; font-weight:600; cursor:pointer; }
  @media print { .bar { display:none; } }"""

# Résumé: Letter, 0.5" margins, Calibri family, sizes per the ruleset, ruled headers.
_RESUME_CSS = """
  @page { size: Letter; margin: 0.5in; }
  body { font: 10pt/1.35 Calibri, Candara, "Segoe UI", Optima, Arial, sans-serif;
         color:#000; max-width: 7.5in; margin: 0 auto; padding: 0 0.2in; }
  h1 { font-size: 14pt; font-weight: bold; text-transform: uppercase; text-align: center;
       letter-spacing:.4px; margin: 0 0 2pt; }
  h1 + p { text-align: center; margin: 0 0 8pt; }   /* contact line under the name */
  h2 { font-size: 12pt; font-weight: bold; text-transform: uppercase;
       border-bottom: 1.5px solid #000; padding-bottom: 2pt; margin: 12pt 0 5pt; }
  h3 { font-size: 10pt; font-weight: bold; margin: 6pt 0 1pt; }
  p { margin: 3pt 0; } ul { margin: 3pt 0 3pt 16pt; padding: 0; } li { margin: 1pt 0; }
  a { color:#000; text-decoration: none; } hr { display:none; }""" + _BAR_CSS

# Cover letter: business-letter format, 1" margins, readable serif, 250-word body.
_LETTER_CSS = """
  @page { size: Letter; margin: 1in; }
  body { font: 11.5pt/1.5 Calibri, "Segoe UI", Garamond, "Times New Roman", serif;
         color:#000; max-width: 6.5in; margin: 0 auto; }
  h1,h2 { font-size: 12pt; font-weight: bold; margin: 0 0 10pt; }
  p { margin: 0 0 11pt; } a { color:#000; }""" + _BAR_CSS


def _page(title: str, body: str, css: str) -> str:
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title>'
            f'<style>{css}</style></head><body>{_BAR}{body}</body></html>')


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8765)
