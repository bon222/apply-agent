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
import html as html_lib
import json
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import markdown as md
from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel

from config import load_config
from app import documents as docgen
from app.agents import build_agents
from app.approvals import ApprovalGate
from app.llm import LLMClient
from app.logging_conf import AuditLogger
from app.mcp_manager import MCPManager
from app.orchestrator import (
    Orchestrator,
    canonical_job_url,
    combine_documents,
    split_documents,
)
from web.sanitization import sanitize_html

STATIC_DIR = Path(__file__).resolve().parent / "static"
_MD_EXT = ["extra", "sane_lists"]

# In-memory registry of background work. Entry-level claims prevent an expensive
# draft/revise/refresh from racing a delete or status change in this web process.
RUNS: dict[str, dict] = {}
_MAX_RUNS = 200
ACTIVE_ENTRY_RUNS: dict[str, str] = {}
ACTIVE_URL_RUNS: set[str] = set()
ACTIVE_GLOBAL_RUNS: set[str] = set()


def _new_run(stage: str, *, partial: bool = False) -> str:
    """Register a background run while bounding completed-run memory."""
    while len(RUNS) >= _MAX_RUNS:
        completed = next((rid for rid, run in RUNS.items()
                          if run.get("status") != "running"), None)
        if completed is None:
            raise HTTPException(503, "too many background operations are already running")
        RUNS.pop(completed)
    run_id = uuid.uuid4().hex[:12]
    RUNS[run_id] = {"status": "running", "stage": stage, "message": "",
                    "result": None, "error": None}
    if partial:
        RUNS[run_id]["partial"] = []
    return run_id


class _State:
    cfg = manager = orch = tracker = profile = email = None
    ready = False
    startup_error = "Starting…"


state = _State()


@asynccontextmanager
async def lifespan(app: FastAPI):
    state.ready = False
    state.startup_error = "Starting…"
    state.cfg = state.manager = state.orch = None
    state.tracker = state.profile = state.email = None
    ACTIVE_ENTRY_RUNS.clear()
    ACTIVE_URL_RUNS.clear()
    ACTIVE_GLOBAL_RUNS.clear()
    manager = None
    cfg = None
    try:
        cfg = load_config()
        logger = AuditLogger(cfg.log_file)
        # The deliberate Approve/Edit/Reject clicks are the human gate here (and are
        # logged), so tool writes issued by the pipeline are auto-allowed.
        approvals = ApprovalGate(cfg.write_prefixes, cfg.read_prefixes, auto_approve=True)
        llm = LLMClient(cfg.llm_base_url, cfg.llm_api_key,
                        cfg.llm_models or cfg.llm_model, logger=logger)
        await asyncio.to_thread(llm.preflight)

        manager = MCPManager(cfg.registry, cfg.root)
        await manager.__aenter__()
        await manager.connect_and_verify()  # live check every enabled server
        await manager.aggregate_tools()
        agents = build_agents(cfg, manager, llm, approvals, logger)
        state.cfg = cfg
        state.manager = manager
        state.tracker = agents["tracker"]
        state.profile = agents["profile"]
        state.email = agents.get("email")
        state.orch = Orchestrator(cfg, manager, agents, llm, logger)
        state.ready = True
        state.startup_error = ""
    except Exception as e:  # noqa: BLE001 — keep the web setup screen reachable
        message = str(e) or type(e).__name__
        if cfg and cfg.llm_api_key not in ("", "not-needed"):
            message = message.replace(cfg.llm_api_key, "<redacted>")
        state.startup_error = message[:2000]
        if manager is not None:
            await manager.__aexit__(None, None, None)
            manager = None

    try:
        yield
    finally:
        state.ready = False
        if manager is not None:
            await manager.__aexit__(None, None, None)


app = FastAPI(title="ApplyAgent", lifespan=lifespan)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"])


def _origin_allowed(origin: str | None, request) -> bool:
    """Reject browser cross-site writes while allowing non-browser local clients."""
    if not origin:
        return True
    expected = f"{request.url.scheme}://{request.url.netloc}".rstrip("/")
    return origin.rstrip("/") == expected


@app.middleware("http")
async def security_headers(request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"} and not _origin_allowed(
            request.headers.get("origin"), request):
        return JSONResponse(status_code=403, content={"detail": "cross-origin writes are not allowed"})
    if (request.url.path.startswith("/api/") and request.url.path != "/api/health"
            and not state.ready):
        return JSONResponse(
            status_code=503,
            content={"detail": "ApplyAgent is not ready", "setup_error": state.startup_error})
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; object-src 'none'; base-uri 'none'; "
        "frame-ancestors 'none'; img-src 'self' data:; "
        "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.get("/api/health")
async def api_health():
    return {"ready": state.ready, "error": state.startup_error if not state.ready else ""}


def _ensure_entry_idle(entry_id: str) -> None:
    action = ACTIVE_ENTRY_RUNS.get(entry_id)
    if action:
        raise HTTPException(409, f"this application is currently {action}; wait for it to finish")


def _claim_entry(entry_id: str, action: str) -> None:
    _ensure_entry_idle(entry_id)
    ACTIVE_ENTRY_RUNS[entry_id] = action


def _release_entry(entry_id: str) -> None:
    ACTIVE_ENTRY_RUNS.pop(entry_id, None)


def _ensure_profile_idle() -> None:
    if "profile" in ACTIVE_GLOBAL_RUNS:
        raise HTTPException(409, "the profile is currently being saved; try again when it finishes")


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


class InterviewPrepReq(BaseModel):
    force: bool = False


class ManualDocumentsReq(BaseModel):
    spec: dict
    note: str = "manual document edit"


class OverrideReq(BaseModel):
    acknowledged: bool = False
    reason: str = ""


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
    if ACTIVE_ENTRY_RUNS or ACTIVE_URL_RUNS or ACTIVE_GLOBAL_RUNS:
        raise HTTPException(409, "wait for background operations to finish before saving the profile")
    ACTIVE_GLOBAL_RUNS.add("profile")
    try:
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
    finally:
        ACTIVE_GLOBAL_RUNS.discard("profile")


# --- pipeline (background run + polling) --------------------------------------
async def _run_apply(run_id: str, url: str, url_key: str):
    def on_stage(name: str, message: str = ""):
        RUNS[run_id].update(stage=name, message=message)
    try:
        result = await state.orch.apply_headless(url, on_stage=on_stage)
        RUNS[run_id].update(status="done", stage="done", result=result)
    except Exception as e:  # noqa: BLE001 — surface, don't crash the server
        RUNS[run_id].update(status="error", stage="error", error=str(e))
    finally:
        ACTIVE_URL_RUNS.discard(url_key)


async def _run_draft_shortlisted(run_id: str, entry_id: str):
    def on_stage(name: str, message: str = ""):
        RUNS[run_id].update(stage=name, message=message)
    try:
        result = await state.orch.draft_shortlisted(entry_id, on_stage=on_stage)
        RUNS[run_id].update(status="done", stage="done", result=result)
    except Exception as e:  # noqa: BLE001 — surface through run polling
        RUNS[run_id].update(status="error", stage="error", error=str(e))
    finally:
        _release_entry(entry_id)


@app.post("/api/apply")
async def api_apply(req: ApplyReq):
    _ensure_profile_idle()
    try:
        url_key = canonical_job_url(req.url)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    if url_key in ACTIVE_URL_RUNS:
        raise HTTPException(409, "this job URL is already being processed")
    run_id = _new_run("queued")
    ACTIVE_URL_RUNS.add(url_key)
    asyncio.create_task(_run_apply(run_id, req.url, url_key))  # long job → poll /api/runs
    return {"run_id": run_id}


@app.post("/api/entries/{entry_id}/draft")
async def api_draft_shortlisted(entry_id: str):
    _ensure_profile_idle()
    _ensure_entry_idle(entry_id)
    await _require_current_status(entry_id, {"shortlisted"})
    run_id = _new_run("queued")
    _claim_entry(entry_id, "being drafted")
    asyncio.create_task(_run_draft_shortlisted(run_id, entry_id))
    return {"run_id": run_id}


async def _run_revise(run_id: str, entry_id: str, instruction: str):
    def on_stage(name: str, message: str = ""):
        RUNS[run_id].update(stage=name, message=message)
    try:
        result = await state.orch.revise_headless(entry_id, instruction, on_stage=on_stage)
        RUNS[run_id].update(status="done", stage="done", result=result)
    except Exception as e:  # noqa: BLE001
        RUNS[run_id].update(status="error", stage="error", error=str(e))
    finally:
        _release_entry(entry_id)


@app.get("/api/runs/{run_id}")
async def api_run(run_id: str):
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(404, "unknown run")
    return run


# --- bulk screening (one isolated sub-agent per posting; no drafts) -----------
# The UI's explicit "Screen" confirmation is the batch approval; like every
# other web write the per-call gate runs auto_approve (see lifespan).
async def _run_screen(run_id: str, urls: list[str], url_keys: set[str]):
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
    finally:
        ACTIVE_GLOBAL_RUNS.discard("screen")
        ACTIVE_URL_RUNS.difference_update(url_keys)


@app.post("/api/screen")
async def api_screen(req: ScreenReq):
    _ensure_profile_idle()
    urls = [u for u in (u.strip() for u in req.urls) if u]
    if not urls:
        raise HTTPException(422, "no URLs to screen")
    try:
        url_keys = {canonical_job_url(url) for url in urls}
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    if "screen" in ACTIVE_GLOBAL_RUNS:
        raise HTTPException(409, "a bulk screening run is already active")
    overlap = url_keys & ACTIVE_URL_RUNS
    if overlap:
        raise HTTPException(409, "one or more job URLs are already being processed")
    run_id = _new_run("screening", partial=True)
    ACTIVE_GLOBAL_RUNS.add("screen")
    ACTIVE_URL_RUNS.update(url_keys)
    asyncio.create_task(_run_screen(run_id, urls, url_keys))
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
    finally:
        _release_entry(entry_id)


@app.post("/api/entries/{entry_id}/refresh")
async def api_refresh(entry_id: str):
    # Rebuild THIS entry's draft against the current profile → pending_review.
    _ensure_profile_idle()
    _ensure_entry_idle(entry_id)
    entry = await _require_current_status(entry_id, {"pending_review", "ready_to_submit"})
    if not entry.get("needs_update"):
        raise HTTPException(409, "this draft already uses the current profile")
    run_id = _new_run("queued")
    _claim_entry(entry_id, "being refreshed")
    asyncio.create_task(_run_refresh(run_id, entry_id))
    return {"run_id": run_id}


async def _run_refresh_all(run_id: str, entry_ids: list[str]):
    done = []

    def on_progress(r: dict):
        done.append(r)
        RUNS[run_id].update(message=f"refreshed {len(done)}…", partial=list(done))
    try:
        result = await state.orch.refresh_all_stale(on_progress=on_progress)
        RUNS[run_id].update(status="done", stage="done", result=result)
    except Exception as e:  # noqa: BLE001
        RUNS[run_id].update(status="error", stage="error", error=str(e))
    finally:
        ACTIVE_GLOBAL_RUNS.discard("bulk_refresh")
        for entry_id in entry_ids:
            _release_entry(entry_id)


@app.post("/api/email/sync")
async def api_email_sync():
    """Check the inbox and auto-update / propose statuses. The user clicking
    'Check email' is the batch approval; auto-applies run under auto_approve and
    are logged with source=email. Runs in the background → poll /api/runs/{id}."""
    if "email" in ACTIVE_GLOBAL_RUNS:
        raise HTTPException(409, "email sync is already running")
    run_id = _new_run("email")
    ACTIVE_GLOBAL_RUNS.add("email")

    async def _run():
        try:
            result = await state.orch.sync_email()
            RUNS[run_id].update(status="done", stage="done", result=result)
        except Exception as e:  # noqa: BLE001
            RUNS[run_id].update(status="error", stage="error", error=str(e))
        finally:
            ACTIVE_GLOBAL_RUNS.discard("email")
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
    _ensure_profile_idle()
    if "bulk_refresh" in ACTIVE_GLOBAL_RUNS:
        raise HTTPException(409, "a bulk refresh is already active")
    entries = await state.orch.list_stale()
    entry_ids = [e.get("entry_id") for e in entries if e.get("entry_id")]
    if not entry_ids:
        raise HTTPException(409, "there are no stale drafts to refresh")
    for entry_id in entry_ids:
        _ensure_entry_idle(entry_id)
    run_id = _new_run("refreshing", partial=True)
    ACTIVE_GLOBAL_RUNS.add("bulk_refresh")
    for entry_id in entry_ids:
        ACTIVE_ENTRY_RUNS[entry_id] = "being refreshed in bulk"
    asyncio.create_task(_run_refresh_all(run_id, entry_ids))
    return {"run_id": run_id}


# --- entries -----------------------------------------------------------------
@app.get("/api/entries")
async def api_entries():
    data = await state.tracker.call("tracker_list_entries", {})
    return data or {"entries": []}


# --- Career Intelligence -----------------------------------------------------
def _markdown_html(text: str) -> str:
    return sanitize_html(md.markdown(text, extensions=_MD_EXT)) if text else ""


@app.get("/api/career-intelligence")
async def api_career_intelligence(role_family: str = ""):
    try:
        return await state.orch.career_intelligence(role_family.strip())
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@app.get("/api/entries/{entry_id}/skill-intelligence")
async def api_skill_intelligence(entry_id: str):
    try:
        data = await state.orch.skill_intelligence(entry_id)
    except ValueError as error:
        if "no entry" in str(error):
            raise HTTPException(404, str(error)) from error
        raise HTTPException(500, "Skill Intelligence could not be loaded") from error
    prep = data.get("interview_prep") or {}
    data["interview_prep_html"] = _markdown_html(prep.get("content", ""))
    return data


async def _run_skill_refresh(run_id: str, entry_id: str):
    def on_stage(name: str, message: str = ""):
        RUNS[run_id].update(stage=name, message=message)
    try:
        result = await state.orch.refresh_skill_intelligence(entry_id, on_stage=on_stage)
        RUNS[run_id].update(status="done", stage="done", result=result)
    except Exception as error:  # noqa: BLE001 — prior analysis remains intact
        RUNS[run_id].update(
            status="error", stage="error", error=(str(error) or type(error).__name__)[:500])
    finally:
        _release_entry(entry_id)


@app.post("/api/entries/{entry_id}/skill-intelligence/refresh")
async def api_skill_intelligence_refresh(entry_id: str):
    _ensure_profile_idle()
    _ensure_entry_idle(entry_id)
    await _require_current_status(entry_id, {
        "recorded", "shortlisted", "flagged", "pending_review", "ready_to_submit",
        "rejected", "submitted", "interviewing", "offer", "declined", "ghosted",
    })
    run_id = _new_run("queued")
    _claim_entry(entry_id, "refreshing Skill Intelligence")
    asyncio.create_task(_run_skill_refresh(run_id, entry_id))
    return {"run_id": run_id}


async def _run_interview_prep(run_id: str, entry_id: str, force: bool):
    def on_stage(name: str, message: str = ""):
        RUNS[run_id].update(stage=name, message=message)
    try:
        result = await state.orch.generate_interview_prep(
            entry_id, force=force, on_stage=on_stage)
        RUNS[run_id].update(status="done", stage="done", result=result)
    except Exception as error:  # noqa: BLE001 — previous cache remains intact
        RUNS[run_id].update(
            status="error", stage="error", error=(str(error) or type(error).__name__)[:500])
    finally:
        _release_entry(entry_id)


@app.post("/api/entries/{entry_id}/interview-prep")
async def api_interview_prep(entry_id: str, req: InterviewPrepReq | None = None):
    _ensure_profile_idle()
    _ensure_entry_idle(entry_id)
    try:
        intelligence = await state.orch.skill_intelligence(entry_id)
    except ValueError as error:
        if "no entry" in str(error):
            raise HTTPException(404, str(error)) from error
        raise HTTPException(409, str(error)) from error
    force = bool(req.force) if req else False
    if intelligence.get("interview_prep_valid") and not force:
        prep = intelligence.get("interview_prep") or {}
        return {"cached": True, "interview_prep": prep,
                "interview_prep_html": _markdown_html(prep.get("content", ""))}
    analysis = intelligence.get("skill_analysis") or {}
    if analysis.get("status") != "ready":
        raise HTTPException(409, "Skill Intelligence must be available before interview preparation")
    run_id = _new_run("queued")
    _claim_entry(entry_id, "preparing for interview")
    asyncio.create_task(_run_interview_prep(run_id, entry_id, force))
    return {"run_id": run_id, "cached": False}


async def _run_career_backfill(run_id: str, entry_ids: list[str]):
    done = []
    def on_progress(result: dict):
        done.append(result)
        RUNS[run_id].update(
            message=f"analyzed {len(done)}/{len(entry_ids)} legacy application(s)…",
            partial=list(done))
    try:
        result = await state.orch.backfill_skill_intelligence(on_progress=on_progress)
        RUNS[run_id].update(status="done", stage="done", result=result)
    except Exception as error:  # noqa: BLE001
        RUNS[run_id].update(
            status="error", stage="error", error=(str(error) or type(error).__name__)[:500])
    finally:
        ACTIVE_GLOBAL_RUNS.discard("career_backfill")
        for entry_id in entry_ids:
            _release_entry(entry_id)


@app.post("/api/career-intelligence/backfill")
async def api_career_backfill():
    _ensure_profile_idle()
    if "career_backfill" in ACTIVE_GLOBAL_RUNS:
        raise HTTPException(409, "Career Intelligence backfill is already running")
    listed = await state.tracker.call("tracker_list_entries", {})
    entries = (listed or {}).get("entries", []) if isinstance(listed, dict) else []
    entry_ids = [entry.get("entry_id") for entry in entries
                 if entry.get("entry_id") and not entry.get("has_skill_analysis")]
    if not entry_ids:
        raise HTTPException(409, "all tracked applications already have Skill Intelligence")
    for entry_id in entry_ids:
        _ensure_entry_idle(entry_id)
    run_id = _new_run("backfill", partial=True)
    ACTIVE_GLOBAL_RUNS.add("career_backfill")
    for entry_id in entry_ids:
        ACTIVE_ENTRY_RUNS[entry_id] = "being analyzed for Career Intelligence"
    asyncio.create_task(_run_career_backfill(run_id, entry_ids))
    return {"run_id": run_id}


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
    review_attempts = documents.get("review_attempts") or []
    skill_intelligence = await api_skill_intelligence(entry_id)
    page_fit = documents.get("page_fit") or {}
    override_eligible = bool(
        documents.get("spec")
        and documents.get("review_pass") is False
        and int(documents.get("blocking_count") or 0) == 0
        and page_fit.get("fits") is True
    )
    def html(t):
        return sanitize_html(md.markdown(t, extensions=_MD_EXT)) if t else ""
    return {
        "entry": meta,
        "resume_html": html(resume),
        "cover_letter_html": html(cover),
        "coverage_notes_html": html(notes),
        "review_html": html(review),
        "review_attempts": [
            {
                "pass": attempt.get("pass"),
                "quality_score": attempt.get("quality_score"),
                "confidence": attempt.get("confidence"),
                "ready": bool(attempt.get("ready")),
                "blocking_count": attempt.get("blocking_count"),
                "ats_rate": attempt.get("ats_rate"),
                "review_html": html(attempt.get("review", "")),
            }
            for attempt in review_attempts
            if isinstance(attempt, dict)
        ],
        # Deterministic measurements, shown next to the model's own opinion so a
        # reader can tell which numbers were computed and which were asserted.
        "ats": documents.get("ats") or None,
        "page_fit": page_fit or None,
        "findings": documents.get("findings") or [],
        "compaction": documents.get("compaction") or None,
        "has_spec": bool(documents.get("spec")),
        "spec": documents.get("spec") or None,
        "override_eligible": override_eligible,
        # Page-accurate preview built from the same StyleSpec the .docx uses, so
        # what is reviewed on screen matches the file that gets sent. Entries
        # drafted before the structured spec existed fall back to the Markdown
        # view above.
        **_preview_html(documents.get("spec")),
        "skill_intelligence": skill_intelligence,
    }


def _preview_html(spec: dict | None) -> dict:
    """Render the stored spec to page-accurate HTML, or nothing if absent."""
    if not spec:
        return {"resume_page_html": "", "cover_letter_page_html": "", "document_css": ""}
    style = state.orch._style()
    out = {"document_css": docgen.document_css(style)}
    try:
        out["resume_page_html"] = docgen.resume_to_html(
            docgen.ResumeSpec.parse(spec["resume"]), style)
    except (KeyError, ValueError):
        out["resume_page_html"] = ""
    try:
        out["cover_letter_page_html"] = docgen.cover_letter_to_html(
            docgen.CoverLetterSpec.parse(spec["cover_letter"]), style)
    except (KeyError, ValueError):
        out["cover_letter_page_html"] = ""
    return out


async def _entry_spec(entry_id: str) -> dict:
    """The stored ApplicationSpec for an entry, or a 404/409 explaining why not."""
    meta = await state.tracker.call("tracker_get_entry", {"entry_id": entry_id})
    if isinstance(meta, dict) and meta.get("error"):
        raise HTTPException(404, meta["error"])
    docs = await state.tracker.call("tracker_get_documents", {"entry_id": entry_id})
    stored = docs.get("documents", {}) if isinstance(docs, dict) else {}
    spec = stored.get("spec")
    if not spec:
        raise HTTPException(
            409, "this entry has no structured document spec — re-run Apply or "
                 "Refresh to regenerate it")
    return spec


def _docx_response(payload: bytes, filename: str) -> Response:
    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/entries/{entry_id}/resume.docx")
async def api_resume_docx(entry_id: str):
    """Render the résumé to Word on demand.

    The .docx is generated from the stored spec at download time rather than
    saved at draft time, so a change to the template or style preset applies to
    every existing entry without spending a single LLM call.
    """
    spec = await _entry_spec(entry_id)
    resume = docgen.ResumeSpec.parse(spec["resume"])
    style = state.orch._style()
    return _docx_response(
        docgen.render_resume_docx(resume, style),
        docgen.document_filename(resume.name, "RESUME"))


@app.get("/api/entries/{entry_id}/cover-letter.docx")
async def api_cover_letter_docx(entry_id: str):
    spec = await _entry_spec(entry_id)
    letter = docgen.CoverLetterSpec.parse(spec["cover_letter"])
    style = state.orch._style()
    return _docx_response(
        docgen.render_cover_letter_docx(letter, style),
        docgen.document_filename(letter.signature or "Candidate", "COVER LETTER"))


@app.get("/api/entries/{entry_id}/resume.txt")
async def api_resume_text(entry_id: str):
    """ATS-safe plain text, for pasting into application forms."""
    spec = await _entry_spec(entry_id)
    resume = docgen.ResumeSpec.parse(spec["resume"])
    return Response(content=docgen.resume_to_text(resume), media_type="text/plain")


async def _set_status(entry_id: str, status: str, source: str = "human", note: str = "",
                      reason: str = "", override_reason: str = ""):
    args = {"entry_id": entry_id, "status": status, "source": source,
            "note": note, "reason": reason}
    if override_reason:
        args["override_reason"] = override_reason
    res = await state.tracker.call(
        "tracker_update_status", args)
    if isinstance(res, dict) and res.get("error"):
        raise HTTPException(404, res["error"])
    return res


async def _require_current_status(entry_id: str, allowed: set[str]) -> dict:
    entry = await state.tracker.call("tracker_get_entry", {"entry_id": entry_id})
    if isinstance(entry, dict) and entry.get("error"):
        raise HTTPException(404, entry["error"])
    current = entry.get("status") if isinstance(entry, dict) else None
    if current not in allowed:
        raise HTTPException(
            409, f"entry is {current!r}; this action requires one of {sorted(allowed)}")
    return entry


@app.post("/api/entries/{entry_id}/status")
async def api_status(entry_id: str, req: StatusReq):
    _ensure_entry_idle(entry_id)
    entry = await _require_current_status(entry_id, {
        "recorded", "shortlisted", "flagged", "pending_review", "ready_to_submit",
        "rejected", "submitted", "interviewing", "offer", "declined", "ghosted",
    })
    allowed = entry.get("allowed_statuses", [])
    if req.status not in allowed:
        choices = ", ".join(allowed) or "no dashboard transitions"
        raise HTTPException(
            409, f"cannot change {entry.get('status')!r} to {req.status!r}; allowed: {choices}")
    return await _set_status(entry_id, req.status, source="human")


@app.post("/api/entries/{entry_id}/approve")
async def api_approve(entry_id: str):
    _ensure_entry_idle(entry_id)
    entry = await _require_current_status(entry_id, {"pending_review"})
    if entry.get("review_pass") is False:
        score = entry.get("review_quality_score")
        confidence = entry.get("review_confidence")
        raise HTTPException(
            409,
            f"automated review has not cleared the quality gate "
            f"(quality {score}, confidence {confidence}); request changes first",
        )
    return await _set_status(entry_id, "ready_to_submit")


@app.post("/api/entries/{entry_id}/approve-override")
async def api_approve_override(entry_id: str, req: OverrideReq):
    """Human exception for ATS/reviewer judgment, never deterministic safety."""
    _ensure_entry_idle(entry_id)
    await _require_current_status(entry_id, {"pending_review"})
    if not req.acknowledged:
        raise HTTPException(
            422, "confirm that you reviewed the documents and accept the remaining warnings")
    docs = await state.tracker.call("tracker_get_documents", {"entry_id": entry_id})
    documents = (docs or {}).get("documents", {}) if isinstance(docs, dict) else {}
    page_fit = documents.get("page_fit") or {}
    if (not documents.get("spec")
            or int(documents.get("blocking_count") or 0) != 0
            or page_fit.get("fits") is not True):
        raise HTTPException(
            409, "override is limited to ATS/reviewer thresholds; fix validation "
                 "findings and page overflow first")
    reason = req.reason.strip()[:500] or (
        "Candidate reviewed the final documents and accepted the remaining "
        "ATS/reviewer warnings.")
    return await _set_status(
        entry_id, "ready_to_submit", source="human", override_reason=reason)


@app.post("/api/entries/{entry_id}/documents")
async def api_manual_documents(entry_id: str, req: ManualDocumentsReq):
    """Save a human-edited structured spec and recompute every mechanical gate."""
    _ensure_profile_idle()
    _ensure_entry_idle(entry_id)
    meta = await _require_current_status(entry_id, {"pending_review", "ready_to_submit"})
    docs = await state.tracker.call("tracker_get_documents", {"entry_id": entry_id})
    documents = (docs or {}).get("documents", {}) if isinstance(docs, dict) else {}
    job_text = documents.get("job_text", "")
    if not job_text:
        raise HTTPException(409, "this draft has no stored job posting")
    profile, _profile_version = await state.orch._load_profile()
    skill_data = await state.tracker.call(
        "tracker_get_skill_analysis", {"entry_id": entry_id})
    analysis = (skill_data or {}).get("skill_analysis") \
        if isinstance(skill_data, dict) else None
    requirements = (
        (analysis or {}).get("observations")
        or state.orch._stored_requirements(analysis)
    )
    raw_spec = json.dumps(req.spec)
    if len(raw_spec) > 200_000:
        raise HTTPException(422, "document structure is too large")
    try:
        bundle = docgen.assemble(
            raw_spec,
            profile=profile,
            style=state.orch._style(),
            job_text=job_text,
            skill_requirements=requirements,
            job_title=meta.get("position", ""),
            years_experience=(profile.get("personal") or {}).get("years_experience"),
            # A manual editor must see exactly what they saved. If it is too
            # long, keep the page finding visible instead of silently deleting
            # another human-selected bullet.
            auto_compact=False,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

    documents.pop("human_override", None)
    documents.update({
        "resume": bundle.get("resume", ""),
        "cover_letter": bundle.get("cover_letter", ""),
        "coverage_notes": bundle.get("coverage_notes", ""),
        "spec": bundle["spec"],
        "findings": bundle["findings"],
        "findings_text": bundle["findings_text"],
        "blocking_count": bundle["blocking_count"],
        "ats": bundle["ats"],
        "page_fit": bundle["page_fit"],
        "compaction": bundle["compaction"],
        "draft": combine_documents(bundle),
        "review_notes": (
            "Human edit saved. Mechanical validation and ATS coverage were "
            "recomputed; the prior semantic reviewer verdict no longer applies."),
        "review_pass": False,
        "review_quality_score": 0.0,
        "review_confidence": 0.0,
        "review_attempts": [],
    })
    note = req.note.strip()[:500] or "manual document edit"
    saved = await state.tracker.call(
        "tracker_update_documents",
        {
            "entry_id": entry_id,
            "documents": documents,
            "note": note,
            "status": "pending_review",
            "status_source": "revision",
        },
        summary=f"Save human-edited application documents for {entry_id}",
    )
    if isinstance(saved, dict) and saved.get("error"):
        raise HTTPException(409, saved["error"])
    return {
        "entry": saved,
        "page_fit": bundle["page_fit"],
        "ats": bundle["ats"],
        "blocking_count": bundle["blocking_count"],
        "override_eligible": (
            bundle["blocking_count"] == 0 and bundle["page_fit"]["fits"]),
    }


@app.post("/api/entries/{entry_id}/reject")
async def api_reject(entry_id: str):
    _ensure_entry_idle(entry_id)
    await _require_current_status(entry_id, {"pending_review", "ready_to_submit"})
    return await _set_status(entry_id, "rejected")


@app.post("/api/entries/{entry_id}/submitted")
async def api_submitted(entry_id: str):
    _ensure_entry_idle(entry_id)
    await _require_current_status(entry_id, {"ready_to_submit"})
    return await _set_status(entry_id, "submitted")


@app.post("/api/entries/{entry_id}/revise")
async def api_revise(entry_id: str, req: ReviseReq):
    # Natural-language edit: an agent redoes the application from the request.
    _ensure_profile_idle()
    _ensure_entry_idle(entry_id)
    await _require_current_status(entry_id, {"pending_review", "ready_to_submit"})
    instruction = req.instruction.strip()
    if not instruction:
        raise HTTPException(422, "describe the change you want")
    run_id = _new_run("queued")
    _claim_entry(entry_id, "being revised")
    asyncio.create_task(_run_revise(run_id, entry_id, instruction))
    return {"run_id": run_id}


@app.post("/api/entries/{entry_id}/shortlist")
async def api_shortlist(entry_id: str):
    _ensure_entry_idle(entry_id)
    await _require_current_status(entry_id, {"flagged"})
    return await _set_status(
        entry_id, "shortlisted", reason="human moved flagged job to shortlist")


@app.post("/api/entries/{entry_id}/reopen")
async def api_reopen(entry_id: str):
    _ensure_entry_idle(entry_id)
    await _require_current_status(entry_id, {"rejected"})
    return await _set_status(entry_id, "pending_review", reason="reopened for review")


@app.delete("/api/entries/{entry_id}")
async def api_delete(entry_id: str):
    _ensure_entry_idle(entry_id)
    res = await state.tracker.call("tracker_delete_entry", {"entry_id": entry_id})
    if isinstance(res, dict) and res.get("error"):
        raise HTTPException(404, res["error"])
    return res


# --- printable documents (real PDF via the browser's Save-as-PDF) -------------
# When a structured spec exists the page is rendered from it with the SAME
# StyleSpec the .docx uses, so Print-to-PDF and the .docx finally produce the
# same geometry. Entries drafted before the spec existed keep the older
# Markdown + hand-written print CSS path below.
@app.get("/api/entries/{entry_id}/print/{doc}", response_class=HTMLResponse)
async def api_print(entry_id: str, doc: str):
    if doc not in ("resume", "cover_letter", "cover"):
        raise HTTPException(404, "doc must be 'resume' or 'cover_letter'")
    docs = await state.tracker.call("tracker_get_documents", {"entry_id": entry_id})
    if isinstance(docs, dict) and docs.get("error"):
        raise HTTPException(404, docs["error"])
    documents = docs.get("documents", {}) if isinstance(docs, dict) else {}

    spec = documents.get("spec")
    if spec:
        style = state.orch._style()
        css = docgen.document_css(style, screen=False)
        if doc == "resume":
            body = docgen.resume_to_html(
                docgen.ResumeSpec.parse(spec["resume"]), style)
            return HTMLResponse(_page(f"{entry_id} — Résumé", body, css))
        body = docgen.cover_letter_to_html(
            docgen.CoverLetterSpec.parse(spec["cover_letter"]), style)
        return HTMLResponse(_page(f"{entry_id} — Cover letter", body, css))

    resume, cover, _ = _docs_of(documents)
    if doc == "resume":
        body = sanitize_html(md.markdown(resume or "*(no résumé)*", extensions=_MD_EXT))
        return HTMLResponse(_page(f"{entry_id} — Résumé", body, _RESUME_CSS))
    if doc in ("cover_letter", "cover"):
        body = sanitize_html(md.markdown(cover or "*(no cover letter)*", extensions=_MD_EXT))
        return HTMLResponse(_page(f"{entry_id} — Cover letter", body, _LETTER_CSS))
    raise AssertionError("validated document kind was not rendered")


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
    safe_title = html_lib.escape(title, quote=True)
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{safe_title}</title>'
            f'<style>{css}</style></head><body>{_BAR}{body}</body></html>')


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8765)
