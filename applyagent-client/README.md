# ApplyAgent — Custom MCP Client (core)

A minimal, config-driven **MCP client** for a job-application assistant. It
connects to three MCP servers, runs a **multi-agent** workflow over their
tools, and enforces an **approval gate + audit logging**.

> Host app → **MCP client** → MCP servers. The agent never calls a server
> directly. MCP standardizes *capability access*; this **client** decides the
> *workflow and control*.

## What it does

You enter your profile once (structured form in the web GUI — personal info,
interests, skills, experience, education, projects), and it becomes the local
knowledge base every document is grounded in. `/apply <url>` then fetches a
posting, scores fit against that profile, and — only for good-fit jobs and only
after a **human approval** — drafts + reviews an application and records it as
*ready to submit*. Nothing is ever auto-submitted. Poor-fit or unreachable jobs
are **recorded as flagged**, never dropped.

## The three servers

| Server | Transport | Owns |
|---|---|---|
| `profile` (`../server-profile/`) | HTTP `:8001` (run separately) | structured profile (read/**write**), Chroma KB + local Ollama embeddings, ATS scoring, `cv://guidelines`, draft/review prompts. No general network access — PII stays local. |
| `jobs` (`../server-jobs/`) | stdio (client-launched) | `fetch_job_posting` — the only server allowed online; output is untrusted. |
| `tracker` (`servers/tracker_stub.py`) | stdio (client-launched) | application state (stub — the real Server 2 swaps in with zero client changes). |

## Workflow

```
/apply <url>
  │
  ▼  fit agent     ── jobs_fetch_job_posting(url)            [least privilege]
  │      └─ job_text starts "Warning:" or fetch fails ─► tracker: create_entry(flagged) ─► done
  ▼  fit agent     ── profile_score_job_fit(job_text)   (queries the profile KB internally)
  │
  ▼  GATE: overall_score ≥ FIT_THRESHOLD ?
  │      └─ no ─► tracker agent: create_entry(flagged, score, critical_gaps) ─► done
  │
  yes
  │
  ▼  profile agent ── profile_get_profile() ─► VERBATIM contact block (exact name/email/links)
  ▼  fit agent     ── profile_query_profile(...) ─► grounding evidence  (no fabrication)
  ▼  builder       ── draft_application PROMPT + evidence ─► draft   (prompt = instructions for OUR LLM)
  ▼  reviewer      ── review_application PROMPT ─► PASS/FAIL + notes  [audits for fabrication]
  ▼  APPROVAL      ── show summary, require human y/N               [human-in-the-loop]
  ▼  tracker       ── create_entry(ready_to_submit, score, documents)
  │
  ▼  print entry id + how to submit MANUALLY
```

### Course concepts applied
- **Namespacing** `<server>_<tool>` (e.g. `profile_query_profile`,
  `jobs_fetch_job_posting`, `tracker_create_entry`); the router maps a
  namespaced call back to `(connection, raw tool name)`. See `app/mcp_manager.py`.
- **Prompt vs tool.** *Tools* perform a task and return information; a *prompt*
  returns an **instruction string** for the client's LLM to run — the server
  never calls an LLM. So `draft_application` / `review_application` are fetched
  then run through our own model. See `app/orchestrator.py`.
- **Multi-agent least privilege.** Four agents — `fit` (fetch/score/evidence),
  `reviewer` (fabrication audit), `profile` (read/edit the profile document),
  `tracker` (records) — each with a narrow tool allow-list it *cannot* exceed.
  The deterministic orchestrator (`main`) routes and owns the gate; drafting
  is a plain LLM call with no tools. See `app/agents.py`.
- **The gate + human-in-the-loop.** `overall_score` vs `FIT_THRESHOLD`, and a
  console y/N before every write. See `app/approvals.py`.

## Setup

Requires **Python 3.11+** (the `mcp` SDK needs ≥3.10). Uses [uv](https://docs.astral.sh/uv/),
same as Server 1.

```bash
cd applyagent-client
uv venv --python 3.12                 # creates .venv
uv pip install -r requirements.txt
cp .env.example .env                  # then edit LLM_BASE_URL / LLM_API_KEY / LLM_MODEL
```

Point `.env` at any **OpenAI-compatible** endpoint (Ollama, LM Studio, vLLM,
OpenAI, …). `FIT_THRESHOLD` (default `0.7`) sets the gate.

### Start the profile server (separately — the client connects, it does not launch it)

```bash
cd ../server-profile
uv venv --python 3.12 && uv pip install -r requirements.txt   # once
uv run python kb.py                  # once, embeds data/profile.json (needs Ollama on :11434)
uv run python profile_server.py     # serves streamable HTTP at http://127.0.0.1:8001/mcp
```

The `jobs` and `tracker` servers are launched automatically by the client over stdio.

### Run the client

```bash
cd ../applyagent-client
uv run python -m app.cli
```

REPL commands: `/apply <url>`, `/list`, `/docs <id>`, `/profile`, `/help`, `/quit`.

On startup it **preflights** the LLM endpoint and every enabled MCP server with a
live check (not a cached tool list) and fails with an actionable message if
anything is down.

### Run the web GUI (optional, additive)

> **Note:** the graded core is the CLI above. The web GUI in `web/` is an
> *additive* layer on top — it reuses the same config, MCP connections, agents,
> and orchestrator, and changes none of the CLI core. (The original spec scoped
> the web dashboard as a "later pass"; this is that pass.)

```bash
cd applyagent-client
uv run python -m web.server          # → http://127.0.0.1:8765
```

The GUI guides the flow so nothing runs out of order: paste a URL → watch the
live pipeline stages → the finished draft parks as **Pending review**. The queue
lists jobs by **position · company · status** (not the raw URL), and each has a
🗑 **delete**. The builder fetches the real `cv://guidelines` resource and follows
it, then the output is split into a **separate résumé and cover letter** — you
review each on its own, expand the reviewer's fabrication audit, and click:

- **Approve** → **Ready to submit**. Two **PDF** buttons — **CV (PDF)** and
  **Cover letter (PDF)** — each a distinct document whose print layout honours the
  ruleset (résumé: Letter, 0.5″ margins, Calibri, 14pt all-caps name, 12pt ruled
  section headers, 10pt body; cover letter: business-letter format). You still
  submit manually;
- **Request changes** → type a plain-English instruction ("make the cover letter
  shorter", "emphasise my ML-evaluation work"); an agent **redoes the whole
  application**, grounded in the same evidence, and parks the new draft for review
  again. It reuses the stored job text + evidence, so it **skips fetch/score** and
  is much quicker than a fresh apply;
- **Reject** → discards the draft.

Poor-fit / unreachable jobs show up **Flagged**, never dropped.

**👤 My profile** (header button) is the structured intake form: personal details
(name + email required), interests & hobbies (they give cover letters
personality), skills, and add/remove cards for experience, education, and
projects. **Save** replaces the profile document via the gated
`profile_update_profile` write and re-embeds the knowledge base locally — the
very next apply uses the new data, no restarts. Validation errors (e.g. missing
email) come back from the server without saving anything.

The human-in-the-loop gate is *relocated*, not removed: instead of a mid-pipeline
console `y/N`, the deliberate Approve/Reject/Revise clicks are the gate, and every
one is written to the same audit log. It talks to the identical tracker MCP
server, so the CLI's `/list` and `/docs` see the same entries.

Endpoints: `POST /api/apply` and `POST /api/entries/{id}/revise` (background runs)
+ `GET /api/runs/{id}` (progress poll); `GET /api/entries`, `GET /api/entries/{id}`;
`POST …/approve|reject|submitted`; `DELETE /api/entries/{id}`;
`GET …/{id}/print/{resume|cover_letter}` (printable → browser Save-as-PDF);
`GET/PUT /api/profile` (the profile editor, routed through the profile agent).

Both the CLI startup and the web startup **preflight** the LLM endpoint and every
enabled MCP server with a live check (not a cached tool list) and fail with an
actionable message if
anything is down.

## Registry format (`mcp_servers.json`)

Per-entry transport; add/remove servers here with no code changes:

```json
{
  "servers": {
    "profile": { "transport": "http",  "url": "http://127.0.0.1:8001/mcp", "enabled": true },
    "jobs":    { "transport": "stdio", "command": "python", "args": ["../server-jobs/jobs_server.py"], "enabled": true },
    "tracker": { "transport": "stdio", "command": "python", "args": ["servers/tracker_stub.py"], "enabled": true }
  }
}
```

- `http`  → connects to a running server at `url`.
- `stdio` → the client launches `command args` and speaks MCP over stdio.
  (`.py` args resolve relative to `applyagent-client/`; a bare `python` uses the
  current interpreter.)

Because every server is just a registry entry, the **real tracker swaps in for
the stub with zero client changes** — same tool names, same namespace.

## Approval rules (editable in `config.py`)

| Prefix (raw tool name)                                   | Policy               |
| -------------------------------------------------------- | -------------------- |
| `create_`, `update_`, `delete_`                          | **write → human y/N** |
| `fetch_`, `score_`, `query_`, `get_`, `list_`, `read_`   | read → auto-allowed  |

Set `AUTO_APPROVE=1` in `.env` to bypass the prompt for non-interactive/testing
runs. The gate is the single human-in-the-loop mechanism; the client never
submits an application for you.

## Audit log

Every tool call and result is written to `applyagent.log` **and** the console,
with candidate PII (profile evidence, drafted documents, raw job text) redacted
and long strings truncated. Fit scores are preserved so the gate decision stays
auditable.

## Layout

```
server-profile/        # profile server (HTTP :8001): structured profile + KB + scoring + prompts
  profile_server.py    #   get/update_profile, query_profile, score_job_fit, cv://guidelines
  kb.py                #   profile.json load/validate, chunking, Ollama embeddings, derived ATS meta
  data/profile.json    #   THE profile document (seeded with the fictional Alex Chen)
server-jobs/
  jobs_server.py       # jobs server (stdio): fetch_job_posting (direct + Jina fallback)
applyagent-client/
  config.py            # .env + registry + approval/logging rules
  mcp_servers.json     # server registry (per-entry transport)
  instructions/        # per-agent system prompts (least-privilege roles)
  skills/apply-to-job.md  # workflow spec doc — not loaded by code, /apply in cli.py is hardcoded
  app/
    mcp_manager.py     # connect (http+stdio), namespace tools, route calls, fetch prompts/resources
    llm.py             # OpenAI-compatible chat + auto tool-calling loop
    agents.py          # Agent = role instruction + tool allow-list (enforced)
    orchestrator.py    # the workflow: fetch → score → GATE → draft → review → approve → record
    approvals.py       # read/write policy + console y/N
    logging_conf.py    # structured, PII-redacted audit log (file + console)
    cli.py             # REPL + startup preflight
  servers/
    tracker_stub.py    # tracker stub (FastMCP over stdio, JSON-backed)
  web/                 # optional GUI (additive) — reuses everything in app/
    server.py          # FastAPI: apply+revise runs, entries, approve/reject/delete, print, profile API
    static/index.html  # single-file UI (guided flow, document preview, PDF, profile editor)
```

## Boundaries

The Project 1 profile-fit server was ported into `server-profile` +
`server-jobs` (same scoring methodology) and is no longer part of this repo.
The graded core is the CLI; the optional `web/` GUI is an
additive layer that reuses `app/` unchanged. Single-user, no auth, and no
persistence beyond `profile.json` + the JSON tracker stub. No invented MCP
capabilities. **No auto-submit** — a human approves every write and submits
every application manually.
