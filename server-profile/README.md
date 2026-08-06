# Profile server (ApplyAgent v2)

The candidate-analysis MCP server: owns the **structured profile document**
(`data/profile.json`), its local Chroma embeddings, semantic retrieval, ATS
scoring, the `cv://guidelines` resource, and the draft/review prompts — the
whole PII domain in one process, offline (only local Ollama for embeddings).

| Surface | Name | Notes |
|---|---|---|
| Tool | `get_profile()` | full profile + derived ATS meta + KB chunk count |
| Tool | `update_profile(profile)` | **write** — validate (name+email required) → re-embed → persist; changes visible immediately, no restart |
| Tool | `query_profile(requirement, k)` | semantic KB search (k 1–10) |
| Tool | `assess_skill_requirements(requirements)` | read-only, maximum 16 skills; returns bounded evidence excerpts, current profile version, and deterministic evidence states |
| Tool | `score_job_fit(job_text, requirements=[])` | ATS-weighted fit heuristic (hard .5 / exp .2 / edu .15 / soft .15, dealbreaker cap); the client supplies its typed, source-grounded v2 capabilities so fit, Career Intelligence, and document scoring use one requirement set. Direct callers without a set retain the conservative local parser. |
| Resource | `cv://guidelines`, `cv://guidelines/{section}` | **content** ruleset — what to say and select. Deliberately carries no typography: the client renders documents deterministically, so formatting is not something the model is asked to get right |
| Resource | `cv://template/{kind}` | `resume`, `cv`, `cover_letter`, `exemplars` — the structural contract (section kinds and their fields) plus a worked JSON example |
| Prompt | `draft_application` | instructs the CLIENT's LLM to emit a structured `ApplicationSpec` (JSON content only) selected from the full profile |
| Prompt | `review_application` | **semantic review only** — grounding, selection, persuasiveness. Formatting, tense, punctuation, length and keyword coverage are verified mechanically client-side before the reviewer runs, so it is told not to spend the review on them. Returns verdict, 0–100 quality, confidence, blockers, and prioritized improvements |

`data/profile.json` is the candidate's **master list**, deliberately longer than any
single résumé. Alongside experience/education/projects it holds `activities`,
`awards`, `certifications`, `languages`, `memberships`, `publications`,
`conferences`, and `coursework`, so those résumé sections have a real source
instead of being inferred. Tailoring happens by *selecting* from this record —
never by editing it.

Profile saves build a complete staging collection before activation, commit the profile JSON and
version together with rollback on ordinary failures, and serialize reads during the swap. This is
failure-atomic inside the single server process; it is not a cross-server or crash-recovery
transaction.

Career Intelligence keeps requirement extraction separate from profile evidence assessment.
The client supplies validated job requirements; this server retrieves one best local profile
chunk per requirement. Named tools require direct lexical support—related technology is not proof
of tool use. For other capabilities, direct support or cosine similarity ≥0.72 is **Strong evidence**,
similarity ≥0.60 is **Partial evidence**, lower similarity is **Not evidenced**, and ambiguous or
low-confidence input is **Unknown**. These labels describe what the stored profile evidences,
never what the candidate definitively possesses. The tool uses the same serialized profile lock
as profile reads, writes, queries, and scoring.

## Run

```bash
uv venv --python 3.12 && uv pip install -r requirements.lock  # exact tested set
uv run python kb.py             # once: embed data/profile.json (needs Ollama + nomic-embed-text)
uv run python profile_server.py # streamable HTTP at http://127.0.0.1:8001/mcp
```

`requirements.txt` is the readable direct-dependency source; `requirements.lock` is the exact
Python 3.12 environment validated by the regression suite. MCP is intentionally held below 2.0
until that separate SDK migration is undertaken.

The profile is normally edited through the ApplyAgent web GUI ("My profile"),
which calls `update_profile` via the client's gated write path. Editing
`data/profile.json` by hand also works — rerun `kb.py` afterwards.

Derived ATS meta (`kb.derive_meta`): highest degree parsed from education
entries; years of experience from the union of employment date intervals (so
career gaps and overlapping roles are not over-counted; override with
`personal.years_experience`); seniority from years. Port **8001** leaves
:8000 free for the original Project 1 server this was ported from.

The client owns the bounded self-improvement policy: a weak or uncertain first
review is fed back to the generator for one grounded repair by default, followed
by a second review. The server prompt supplies the audit contract but never
calls the LLM or changes tracker state itself.
