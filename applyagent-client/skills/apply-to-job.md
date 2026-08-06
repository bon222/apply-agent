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
  `query_profile`, `assess_skill_requirements`; prompts `draft_application`,
  `review_application`; resources `cv://guidelines`, `cv://template/{kind}`.
- `jobs` server: tool `fetch_job_posting`.
- `tracker` server (stub): tools `create_entry`, `list_entries`, `get_entry`,
  `get_documents`, `update_documents`, `update_status`, `delete_entry`,
  `mark_needs_update`, `list_stale`, `update_skill_analysis`,
  `get_skill_analysis`, `get_skill_patterns`, `update_interview_prep`,
  `get_interview_prep`.

## Execution
1. Validate `url` (`^https?://`).
2. **fit agent**: `jobs_fetch_job_posting(url)`.
   - fetch fails or returns no readable `job_text` ⇒ tracker
     `create_entry(status=flagged, reason=…)` ⇒ **output the entry id, stop**.
3. **Planner**: isolate the real job body; extract typed reusable capabilities;
   reject navigation, products/context, legal text, ungrounded quotes, and invalid
   enums. Fall back to the conservative deterministic extractor if needed.
4. **fit agent**: `profile_score_job_fit(job_text, requirements)` and
   `profile_assess_skill_requirements(requirements)` using that one vetted set.
5. **Gate** on `overall_score` vs `FIT_THRESHOLD` (default 0.7):
   - below ⇒ tracker `create_entry(status=flagged, score, critical_gaps)` ⇒ stop.
6. **profile agent**: `profile_get_profile()` → verbatim contact block;
   **fit agent**: `profile_query_profile(...)` for the key requirements → evidence.
7. **generator** (a no-tools LLM step): run the `draft_application` prompt (job
   text + evidence + `cv://guidelines`) through the configured client LLM. It
   returns an **`ApplicationSpec`** — structured content only. The model never
   emits a formatted document.
8. **Deterministic rendering and measurement** (no LLM): render the spec to
   `.docx`, Markdown, and ATS-safe plain text; run the mechanical ruleset
   (tense, pronouns, terminal periods, dates, phone/GPA, page budget) and diff
   every figure against its source bullet; score literal ATS coverage against
   the same vetted requirement set. An over-budget résumé drops its least
   job-relevant whole bullets rather than being rewritten.
9. **Reviewer Agent**: run the `review_application` prompt → verdict, quality,
   confidence, blocking issues, and improvements. The reviewer judges semantics
   only; formatting is already machine-guaranteed.
10. **Bounded repair**: any blocking violation, missed ATS target, or weak or
    uncertain review returns the *measured* findings to the generator, followed
    by re-review, up to `MAX_REVIEW_PASSES` (1–3; default 2). A final result
    below either configured threshold remains `pending_review` and cannot be
    approved.
11. **Approval**: human y/N on the fit + review summary before a tracker write.
12. **tracker Executor**: create/update the canonical entry, storing the spec
    (not rendered text) plus the skill analysis. A gate-cleared application may
    become `ready_to_submit`; a blocked one remains `pending_review`.

## Output
- The canonical tracker **entry id**, review metrics/status, and manual-submit
  instructions. Nothing is ever auto-submitted.
