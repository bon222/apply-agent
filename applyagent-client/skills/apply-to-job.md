# Skill: apply-to-job

A SKILL.md-style description of the end-to-end apply flow, for reuse/extension.

## Inputs
- `url` — the job-posting URL (must start with `http://` or `https://`).

## Agent roles
- **Planner/Main Agent** (`Orchestrator`): validates the request, selects and
  sequences the workflow, owns deterministic gates, delegates, and has no MCP
  tool allow-list of its own.
- **Executor Agents**: `fit`, `profile`, and `tracker` perform the MCP work for
  this skill. Each can see and call only its configured namespace allow-list.
- **Reviewer Agent**: independently audits the draft and may re-query grounded
  profile evidence, but cannot write, approve, or submit.

## Tools & surfaces used
- `profile` server: tools `get_profile`, `update_profile`, `score_job_fit`,
  `query_profile`; prompts `draft_application`, `review_application`; resource
  `cv://guidelines`.
- `jobs` server: tool `fetch_job_posting`.
- `tracker` server (stub): tools `create_entry`, `list_entries`, `get_entry`,
  `get_documents`, `update_documents`, `update_status`, `delete_entry`,
  `mark_needs_update`, and `list_stale`.

## Execution
1. Validate `url` (`^https?://`).
2. **fit agent**: `jobs_fetch_job_posting(url)`.
   - fetch fails or returns no readable `job_text` ⇒ tracker
     `create_entry(status=flagged, reason=…)` ⇒ **output the entry id, stop**.
3. **fit agent**: `profile_score_job_fit(job_text)`.
4. **Gate** on `overall_score` vs `FIT_THRESHOLD` (default 0.7):
   - below ⇒ tracker `create_entry(status=flagged, score, critical_gaps)` ⇒ stop.
5. **profile agent**: `profile_get_profile()` → verbatim contact block;
   **fit agent**: `profile_query_profile(...)` for the key requirements → evidence.
6. **generator Executor**: run the `draft_application` prompt (job text +
   evidence + `cv://guidelines`) through the configured client LLM → draft.
7. **Reviewer Agent**: run the `review_application` prompt → verdict, quality,
   confidence, blocking issues, and improvements.
8. **Bounded repair**: a weak/uncertain review returns structured feedback to
   the generator, followed by re-review, up to `MAX_REVIEW_PASSES` (1–3; default
   2). A final result below either configured threshold remains
   `pending_review` and cannot be approved.
9. **Approval**: human y/N on the fit + review summary before a tracker write.
10. **tracker Executor**: create/update the canonical entry. A gate-cleared
    application may become `ready_to_submit`; a blocked one remains
    `pending_review`.

## Output
- The canonical tracker **entry id**, review metrics/status, and manual-submit
  instructions. Nothing is ever auto-submitted.
