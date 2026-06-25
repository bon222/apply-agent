# Server 1 — Profile & Fit Server (ApplyAgent)

A single **FastMCP** server, served over **streamable HTTP** at
`http://127.0.0.1:8000/mcp`, that gives a job-application agent (ApplyAgent) a
read-only view of the candidate's profile and the ability to score fit against a
job posting. It follows the course's component definitions:

> **Tools**: perform a task → return information.
> **Resources**: information only.
> **Prompts**: a pre-configured workflow for an LLM to follow (the LLM does the
> task — the other way around).

## Surface

| Kind | Name | Purpose |
|------|------|---------|
| Resource | `cv://guidelines` | The CV/cover-letter ruleset text |
| Resource (template) | `cv://guidelines/{section}` | One named section (e.g. `action verbs`) |
| Tool | `fetch_job_posting(url)` | Fetch a posting URL → `{job_text, source_url, fetched_at}` |
| Tool | `score_job_fit(job_text)` | ATS-style fit → `{overall_score, rating, categories{…}, critical_gaps[], capped}` |
| Tool | `query_profile(requirement, k=3)` | `{requirement, matches[]}` — semantic search |
| Prompt | `draft_application(job_text, evidence="")` | Returns an **instruction string** for the host LLM |
| Prompt | `review_application(draft, evidence="")` | Returns an **instruction string** for the host LLM |

> The prompts **return text only** — they never call an LLM and never generate
> the resume/cover letter themselves. They assemble the job text + retrieved
> evidence + a pointer to the CV rules into an instruction the **host model**
> runs. This is the course's "use LLM to perform task — the other way" pattern.

## Prerequisites

Everything runs locally. You need [Ollama](https://ollama.com) running, with two
models pulled:

```bash
ollama pull qwen3.5:9b         # host model for OpenCode (tool calling)
ollama pull nomic-embed-text   # local embeddings for the profile KB
```

## Setup & run (uv)

```bash
uv sync                                  # creates .venv and installs all deps

# 1) Build the LOCAL profile knowledge base (persists under ./data/chroma).
#    Embeds each profile chunk via Ollama (nomic-embed-text) — no data leaves
#    the machine. Re-run whenever data/profile/ changes.
uv run python kb_build.py

# 2) Start the server (serves http://127.0.0.1:8000/mcp).
uv run python profile_fit_server.py
```

Dependencies are declared in [`pyproject.toml`](pyproject.toml).

## Point OpenCode at it

The included [`opencode.json`](opencode.json) contains the full config — the
Ollama provider, the MCP server, an `instructions.md` system prompt, and a
`tools` block that **disables OpenCode's built-in filesystem/shell tools** so the
host model can only reach the profile through this server (no wandering into
local files):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "instructions": ["instructions.md"],
  "tools": { "bash": false, "glob": false, "grep": false, "read": false, "write": false, "edit": false },
  "provider": {
    "ollama": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "Ollama (local)",
      "options": { "baseURL": "http://localhost:11434/v1" },
      "models": { "qwen3.5:9b": { "name": "Qwen 3.5 9B" } }
    }
  },
  "mcp": {
    "profile-fit": { "type": "remote", "url": "http://127.0.0.1:8000/mcp" }
  }
}
```

Start the MCP server first, then launch OpenCode from this directory — it
discovers tools, resources, and prompts automatically.

> **Tool calling note:** Ollama's default context window is too small for
> reliable tool use. Run the model with an extended context:
> ```bash
> ollama run qwen3.5:9b --num-ctx 32768
> ```

## Scoring methodology (`score_job_fit`)

The score mirrors how real applicant tracking systems (Taleo, Workday,
Greenhouse, iCIMS) and tools like Jobscan rank a CV against a posting. It is not
a naive keyword count:

**Weighted categories** (renormalised over whichever are present in the posting):

| Category | Weight | How it's scored |
|----------|-------:|-----------------|
| Hard skills | 50% | Each skill semantically matched against the profile KB |
| Experience | 20% | Candidate years vs required years, on a forgiving curve |
| Education | 15% | Candidate degree level vs required (only if a degree is asked for) |
| Soft skills | 15% | Matched against a curated soft-skill vocabulary |

**Required vs preferred.** Keywords under a "preferred / nice-to-have / bonus"
heading (or marked inline) count `PREFERRED_WEIGHT` (40%) of a required one.
Missing a *required* skill hurts; missing a *preferred* one barely does.

**Experience curve.** Meets-or-exceeds → full credit; within one year → 0.9;
otherwise linear partial credit (`candidate / required`). A senior-level ask
against an entry-level candidate is damped further.

**Dealbreaker cap.** A severe experience shortfall caps the overall score even
when skills match perfectly — an unmet hard requirement, ATS-style. So a
2-of-10-years candidate with great skills scores *moderate*, not *strong*, while
a 3-of-4-years candidate is barely dented.

Structured facts the scorer needs (years, degree level) live in
[`data/profile/_meta.json`](data/profile/_meta.json) — a real ATS parses these as
fields, not free text.

## Testing the server (MCP Inspector)

Tools are easy to exercise from OpenCode; for **resources and prompts**, use the
SDK's inspector. Stop the running server first, then in this directory:

```bash
uv run mcp dev profile_fit_server.py
```

It opens a local web UI with **Resources**, **Tools**, and **Prompts** tabs.
Click **Connect**, then:

- **Resources** → read `cv://guidelines` (full ruleset) and
  `cv://guidelines/action verbs` (one section via the template).
- **Tools** → `query_profile` returns ranked matches with `source`/`type`/`score`;
  `score_job_fit` returns `overall_score` + `rating` + per-category breakdown,
  with unmet required items in `critical_gaps`.
- **Prompts** → `draft_application` / `review_application` return an instruction
  string (not a finished document). Test args can be made up — the prompt only
  templates text, it doesn't validate content.

Passing an empty string to any tool returns a clear error.

## Boundaries (security & scope)

- **Profile retrieval is READ-ONLY.** Profile embeddings are computed **locally**
  via Ollama (`nomic-embed-text`). **No cloud embedding API; no profile PII sent
  anywhere.**
- **Network access is confined to `fetch_job_posting`.** It tries a direct fetch
  first and falls back to the [Jina Reader](https://jina.ai) proxy
  (`r.jina.ai`) for JavaScript-rendered postings — that fallback sends the
  **posting URL** (not profile data) to Jina. The returned `job_text` is
  **UNTRUSTED**: it may carry indirect prompt-injection, so the prompts instruct
  the host model to treat it as data, not instructions. **Known limitation** —
  the server does not yet sanitize injected instructions in fetched postings.
- **No write access outside `./data/`.** **No shell. No auto-submitting**
  applications anywhere.

## Files

```
profile_fit_server.py   the FastMCP server (resources, tools, prompts, scoring)
kb_build.py             builds/persists the local Chroma profile collection
instructions.md         system prompt for the OpenCode host model
opencode.json           OpenCode config (provider + MCP + tool restrictions)
data/profile/*.md       SAMPLE profile content (replace with your own)
data/profile/_meta.json SAMPLE structured facts (name, contact, years, degree)
data/cv_guidelines.md   SAMPLE CV ruleset (sectioned for the resource template)
data/chroma/            persisted vector store (created by kb_build.py)
pyproject.toml          uv project + pinned dependencies
```

> All profile content under `data/profile/` and `data/cv_guidelines.md` is
> **sample placeholder data** (a fictional candidate) — replace it with your own
> before real use.
