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
| Tool | `score_job_fit(job_text)` | ATS-weighted score (hard .5 / exp .2 / edu .15 / soft .15, dealbreaker cap), with required/preferred structured requirements kept separate |
| Resource | `cv://guidelines`, `cv://guidelines/{section}` | CV/cover-letter ruleset |
| Prompt | `draft_application`, `review_application` | instruction strings for the CLIENT's LLM; review returns verdict, 0–100 quality, confidence, blockers, and prioritized improvements |

## Run

```bash
uv venv --python 3.12 && uv pip install -r requirements.txt   # once
uv run python kb.py             # once: embed data/profile.json (needs Ollama + nomic-embed-text)
uv run python profile_server.py # streamable HTTP at http://127.0.0.1:8001/mcp
```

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
