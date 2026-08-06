# ApplyAgent web workspace — interface design

The web GUI is an additive front-end over the same client core the CLI uses: identical
configuration, MCP connections, agents, orchestrator, and approval semantics. This document
records the interface contract — what the destinations are, why the product is organized this
way, and the rules any change to `web/static/index.html` must preserve.

## Organizing principle

The interface is organized by **user intent**, not by data structure. A job search has six
recurring intents, and each gets a stable destination that is always reachable from the
navigation rail:

1. **Overview** — current workload, contextual tasks, outcome summary, recent applications.
2. **Applications** — searchable, filterable tracker. Selecting one opens a full detail workspace.
3. **New application** — one URL, one primary action, and the complete apply progress sequence.
4. **Bulk screening** — isolated screening, explicit batch authorization, per-item progress,
   partial results.
5. **Career Intelligence** — portfolio patterns, role filter, evidence drill-down, backfill,
   interview preparation.
6. **Profile** — structured candidate source data, explicit save, stale-draft consequences.

Email suggestions, stale drafts, and setup failures are **contextual tasks** surfaced inside these
destinations rather than peer destinations of their own — they are conditions to resolve, not
places to visit. Application detail keeps review/approval, revisions, downloads and previews,
validation findings, ATS results, skill evidence, interview prep, status history, and archived
draft versions together, because they are all answers to one question: *is this application ready
to send?*

The alternative — a single two-pane workbench whose right side alternates between unrelated
views — was rejected because destinations disappeared into a changing pane, creation competed
with tracking in the same shell, and the next meaningful action was distributed across the list,
the detail guide, the action row, and notification cards.

## Design system

- Neutral light workspace with one indigo primary colour. Semantic green/amber/red are always
  paired with an icon and text, never used as the sole status signal.
- 4/8px spacing rhythm, 12px controls, 14px body copy, 20–28px page hierarchy, restrained
  borders. No decorative gradients, glass, or ambient animation.
- Reusable primitives: page headers, panels, task rows, notices, badges, buttons, fields,
  progress steps, stat blocks, disclosures, dialogs, and empty/error states.
- Framework-free. The UI is one static HTML file with inline CSS and JavaScript, served by
  FastAPI. This keeps the client's dependency surface small enough to audit.

## Responsive and accessibility rules

- **Desktop:** 224px stable navigation rail plus a centred content canvas. Generated documents
  retain their real print geometry inside an intentional horizontal preview scroller — the
  preview must never reflow, because it represents the file an employer receives.
- **Mobile (~390px):** navigation becomes a horizontally scrollable destination bar; controls
  stack; tracker rows become labelled application cards rather than a wide table; touch targets
  stay at least 44px. Document previews keep their local scrolling for the reason above.
- Visible `:focus-visible` treatment, semantic landmarks and headings, associated labels, live
  status regions, focus-managed dialogs, reduced-motion support, a skip link, and no hover-only
  action.
- Consequential actions (approve, reject, delete, batch authorization, override) use a
  focus-managed confirmation dialog, never a bare native `confirm()`.

## Invariants

Changes to the interface must not alter any of the following, all of which are enforced
server-side and covered by tests:

- web API routes and request/response shapes;
- MCP tool contracts and the agent allow-lists;
- orchestration order, fit scoring, or the review/repair loop;
- tracker status transitions and `allowed_statuses` — the client renders the next valid steps the
  server reports, and never computes its own;
- approval gates, stale-draft semantics, posting deduplication, and operation guards;
- server-side output sanitization. Generated Markdown and intelligence content are sanitized at
  the server boundary; frontend link handling is restricted to `http`/`https`. The frontend is
  not the security boundary.

## Workflow reachability

Every workflow the client supports has an unambiguous home:

| Workflow | Destination |
|---|---|
| Single-URL apply | New application → application detail |
| Bulk screening, including per-item partial failures | Bulk screening |
| Résumé/CV and cover-letter inspection | Application detail → Documents |
| Approve, reject, revise, reopen | Application detail → Next action |
| Direct spec editing and bounded human override | Application detail → Quality |
| Profile edit/save with unsaved-change protection | Profile |
| Stale-draft explanation, individual and bulk refresh | Overview task, application detail |
| Employer outcomes via server-provided `allowed_statuses` | Applications |
| Email sync, auto-applied results, confirm/dismiss, unmatched mail | Applications, Overview task |
| Career patterns, recurring gaps, role filter | Career Intelligence |
| Per-application skill evidence and drill-down | Application detail → Skill Intelligence |
| Skill refresh and legacy backfill | Application detail, Career Intelligence |
| Cached and regenerated interview preparation | Application detail → Skill Intelligence |
| Review attempts, validation findings, ATS and page-fit results | Application detail → Quality |
| Status history and archived draft count | Application detail → Activity |
| Duplicate postings and in-flight conflicts | Operation notices driven by the existing 409s |
| Degraded startup | Disabled navigation plus a full setup problem view |

## Verification approach

The interface is verified two ways. Static contract tests (`tests/test_web_ui.py`) assert the
structural guarantees that must not regress. Browser verification runs against
`scripts/browser_fixture_server.py`, a deterministic fixture API that serves ready, stale,
review-blocked, submitted, partial-bulk, and cached-prep states without touching real profile or
tracker data — plus the real web server in its degraded-startup state. Both desktop (1440×900)
and mobile (390×844) geometry are checked for shell overflow.
