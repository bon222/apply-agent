# Skill: apply-to-job

A SKILL.md-style description of the end-to-end apply flow, for reuse/extension.

## Inputs
- `url` — the job-posting URL (must start with `http://` or `https://`).

## Tools & surfaces used
- `profile` server: tools `get_profile`, `update_profile`, `score_job_fit`,
  `query_profile`; prompts `draft_application`, `review_application`; resource
  `cv://guidelines`.
- `jobs` server: tool `fetch_job_posting`.
- `tracker` server (stub): tools `create_entry`, `list_entries`,
  `get_documents`, `update_status`, `get_entry`.

## Execution
1. Validate `url` (`^https?://`).
2. **fit agent**: `jobs_fetch_job_posting(url)`.
   - `job_text` starts with `"Warning:"` **or** fetch fails ⇒ tracker
     `create_entry(status=flagged, reason=…)` ⇒ **output the entry id, stop**.
3. **fit agent**: `profile_score_job_fit(job_text)`.
4. **Gate** on `overall_score` vs `FIT_THRESHOLD` (default 0.7):
   - below ⇒ tracker `create_entry(status=flagged, score, critical_gaps)` ⇒ stop.
5. **profile agent**: `profile_get_profile()` → verbatim contact block;
   **fit agent**: `profile_query_profile(...)` for the key requirements → evidence.
6. **builder**: run the `draft_application` prompt (job_text + evidence) through
   the LLM → draft (uses ONLY the evidence — no fabrication).
7. **reviewer agent**: run the `review_application` prompt → PASS/FAIL + notes.
8. **Approval**: human y/N on the fit + review summary.
9. **tracker agent**: `create_entry(status=ready_to_submit, score, documents)`.

## Output
- The created tracker **entry id** and its status, plus manual-submit
  instructions. Nothing is ever auto-submitted.
