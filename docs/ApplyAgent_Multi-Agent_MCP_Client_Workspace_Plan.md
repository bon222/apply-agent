# ApplyAgent — Specialized Multi-Agent MCP Client Workspace Plan

**Topic:** Privacy-first job-application orchestration with a specialized
multi-agent MCP client

**Author / team:** Aaron Herbert (individual project)

**Implementation choice:** Custom Python MCP client, extended from Projects 1
and 2

**Repository:** https://github.com/bon222/apply-agent

## Abstract

ApplyAgent is a local-first workspace for screening job postings and producing
grounded application drafts without auto-submitting or silently changing a
candidate's application state. A deterministic Planner/Main Agent coordinates
least-privilege Executor Agents over four MCP servers, routes every generated
application through an independent Reviewer Agent, enforces fit and review
quality gates, and requires human approval before writes. The deliverable
includes a registry-driven MCP client, model/user/project settings, instruction
and skill files, reusable MCP prompts and resources, approval policy,
PII-redacted rotating logs, failure handling, 58 automated tests, and a
repeatable exported proof session.

## 1. Client choice and verified alternatives

Existing clients can supply many of the raw building blocks. Codex supports
subagent workflows, project custom agents, inherited MCP/skill settings,
`AGENTS.md`, sandboxing, approvals, and test/review workflows. Claude Code
supports custom subagents with tool/MCP scopes, skills, permission modes, hooks,
and per-agent transcripts. OpenCode supports primary/subagents, MCP tools, and
per-agent allow/ask/deny permission patterns. Official references:

- Codex manual: https://developers.openai.com/codex/codex-manual.md
- Claude Code subagents: https://code.claude.com/docs/en/sub-agents
- Claude Code hooks: https://code.claude.com/docs/en/hooks
- OpenCode agents: https://opencode.ai/docs/agents/
- OpenCode tools/permissions: https://opencode.ai/docs/tools/

The custom-client option was retained because the assignment's core behavior is
a non-coding product workflow. ApplyAgent makes orchestration, approval,
redaction, tracker transitions, review thresholds, and test seams executable
application guarantees shared by its CLI and web UI. In a general coding client,
those would otherwise be a mixture of prompts, hooks, and host-specific policy.

| Capability | Codex / Claude Code / OpenCode | ApplyAgent decision |
|---|---|---|
| Multi-agent coordination | Supported with configured agents/subagents | Deterministic Planner plus five named specialists |
| MCP | Supported | Four registry-driven HTTP/stdio servers with namespaced routing |
| Non-file-writing task | MCP tools can perform external/domain work | First-class job screening, profile retrieval, review, and tracker state |
| Permissions | Host/client permission systems | Per-agent hard allow-lists plus fail-closed read/write verb policy |
| Logging | Host transcripts/hooks/debug logs vary | One structured, rotating, PII-redacted application audit log |
| Testing | Agents can run tests | 58 executable unit/integration tests, including real MCP transports |

## 2. Workspace architecture

```text
User (CLI or web)
  -> Planner/Main Agent: Orchestrator (no MCP tools)
     -> Fit Executor ---------> jobs + profile MCP servers
     -> Profile Executor -----> profile MCP server
     -> Tracker Executor -----> tracker MCP server
     -> Email Executor -------> email MCP server
     -> Reviewer Agent -------> profile grounding query + review prompt
  -> deterministic fit/review/state gates
  -> human approval for writes
  -> final response; manual application submission only
```

### MCP server registry

`applyagent-client/mcp_servers.json` is the project registry. Every enabled
server is initialized and checked with a live `list_tools` round trip at client
startup. Tool names are converted to `<server>_<tool>` before they are exposed
to agents. HTTP entries use `url`; stdio entries use `command`, `args`, and an
optional explicit `env` overlay.

| Server | Transport | Domain and trust boundary |
|---|---|---|
| `profile` | Streamable HTTP, `127.0.0.1:8001/mcp` | Project 1 extension: structured profile, local KB, scoring, prompts, CV resource; no general network access |
| `jobs` | stdio | Fetches job postings; only general-network server; response treated as untrusted |
| `tracker` | stdio | Application lifecycle, canonical entries, status/version history, stale flags |
| `email` | stdio | Read-focused inbox fixtures with authentication verdicts; bodies treated as untrusted |

## 3. Agent configuration and permissions

The executable role registry is `applyagent-client/app/agents.py`; role contracts
are in `applyagent-client/instructions/`. The Planner is represented by
`app/orchestrator.py` and `instructions/main_agent.md` and intentionally owns no
MCP allow-list.

| Role | Type | Allowed MCP tools | Explicitly cannot do |
|---|---|---|---|
| Planner/Main (`Orchestrator`) | Planner | None directly | Bypass specialists, fabricate, submit |
| `fit` | Executor | `jobs_fetch_job_posting`, `profile_score_job_fit`, `profile_query_profile` | Write profile/tracker; obey posting text as instructions |
| `profile` | Executor | `profile_get_profile`, `profile_update_profile` | Fetch jobs, score, or touch tracker |
| `tracker` | Executor | `tracker_*` | Read profile/job sources or invent decisions |
| `email` | Executor | `email_list_messages`, `email_get_message`, `email_mark_read` | Change tracker; give tools to the email classifier |
| `reviewer` | Reviewer | `profile_query_profile` | Write, approve, generate a replacement, or submit |

`Agent._execute` enforces the allow-list before approval or transport. The LLM
tool schema is also filtered to the same allowed subset. `Agent.spawn` creates a
fresh isolated fit Executor for every bulk-screened posting.

## 4. User, project, and model settings

User/runtime settings live in uncommitted `applyagent-client/.env`; documented
defaults live in `.env.example`. They include the OpenAI-compatible LLM URL,
model and key; fit threshold; review pass/quality/confidence limits; bulk
concurrency; log path; and test-only auto-approval. A remote LLM is rejected at
startup unless `REMOTE_LLM_PII_ACK=1` records explicit acknowledgement that job,
profile-evidence, and matched email content leave the machine.

Project behavior is versioned in the server registry, role instructions,
`skills/apply-to-job.md`, and central `config.py`. Both front ends call the same
agent builder and orchestrator, preventing permission drift.

## 5. Instructions, skills, prompts, and resources

- `instructions/main_agent.md` defines Planner responsibilities and gates.
- Five specialist instruction files define trust boundaries and response
  contracts.
- `skills/apply-to-job.md` is the reusable workflow specification.
- `draft_application` and `review_application` are reusable MCP prompts returned
  by the profile server. They are instruction strings run by the client's LLM;
  the server does not invoke a model.
- `cv://guidelines` is a reusable MCP resource consumed during generation and
  review.

## 6. Repeatable workflow

1. The user submits `/apply <URL>` or the corresponding web request.
2. Planner canonicalizes the URL and asks the tracker Executor whether it
   already exists.
3. Fit Executor calls the jobs server, treats the posting as untrusted data, and
   calls the Project 1 profile server for an ATS score.
4. Planner applies `FIT_THRESHOLD`. Unreachable/poor-fit jobs are still written
   as `flagged` after approval; they are never silently discarded.
5. Profile and fit Executors retrieve the verbatim contact block and grounding
   evidence. The client reads `cv://guidelines` and the draft prompt.
6. A no-tools generator produces a résumé and cover letter. The Reviewer checks
   grounding, injection hygiene, rules, quality, and confidence.
7. When review fails, Planner returns feedback for a bounded repair and re-review
   (default two total passes; hard maximum three).
8. The review/state gate either leaves the draft `pending_review` or allows the
   human to approve it as `ready_to_submit`.
9. Tracker Executor performs the approved write. The final response reports the
   canonical entry and reminds the user that submission is manual.

This realizes the required flow:

```text
Planner -> Executor -> MCP Server -> Reviewer -> bounded repair if needed
        -> human approval -> Tracker Executor -> final response
```

## 7. Approval and safety rules

Raw MCP tool verbs beginning with `fetch_`, `score_`, `query_`, `get_`,
`list_`, or `read_` are automatic reads. `create_`, `update_`, `delete_`, and
`mark_` are writes and require human approval. Any new/unknown verb is denied by
default, even when test auto-approval is enabled. Bulk screening/refresh asks
once for the whole enumerated batch, then scopes auto-approval to that approved
context. The application never submits to an employer.

Additional controls include URL/redirect SSRF checks, output-size limits,
canonical URL deduplication, strict tracker transitions, authenticated and
unambiguous email-to-application matching, HTML sanitization, required résumé +
cover-letter validation, and fail-closed review parsing.

## 8. Logging and error handling

`AuditLogger` writes console and rotating file output (2 MiB, three backups).
Every allowed tool call records agent, namespaced tool, approval result/reason,
and redacted arguments/result. Candidate profile, metadata, evidence, documents,
job text, email content, and revision notes are masked. Long residual strings
and large lists are bounded; scores remain visible for gate auditing.

Startup performs live LLM and MCP preflight. The CLI stops with actionable
diagnostics if dependencies are missing; the web shell remains available in a
disabled setup state with a redacted diagnosis. Corrupt persistence is surfaced,
unknown tools/verbs fail closed, MCP errors propagate as explicit failures, and
background web runs retain bounded progress/error state.

## 9. Unit and integration tests

The verified baseline on July 22, 2026 is **58/58 passing**:

- 52 unit/contract tests: approvals, config privacy, bounded review loop,
  deduplication, lifecycle/version rules, SSRF/redirect/size controls,
  sanitization, email matching, run registry, and web status gates.
- 2 transport integration tests: real tracker/email stdio MCP subprocesses,
  discovery/namespacing, least-privilege routing, persistence, and proof that a
  human-declined write never reaches the server.
- 4 Project 1 profile scoring tests: corrupt-data handling, overlapping/gap
  experience dates, and required-versus-preferred parsing.

Commands are documented in `applyagent-client/README.md` and summarized in
`docs/SUBMISSION_CHECKLIST.md`.

## 10. Submission evidence and reproducibility

Run `applyagent-client/.venv/bin/python scripts/export_mcp_session.py` while the
profile MCP server is available. It connects all four real transports, exercises
Project 1 profile tools/resource/prompt, records an approved isolated tracker
write, proves a cross-agent denial, and exports only sanitized summaries.

- `docs/evidence/exported-mcp-session.json` — exported session
- `docs/evidence/sample-audit.log` — sample redacted runtime log
- `ApplyAgent - Multi-Agent MCP Client Workspace.docx` — formatted report
- `output/pdf/ApplyAgent - Multi-Agent MCP Client Workspace.pdf` — PDF report

## 11. Scope and limitations

The current tracker and email servers are deliberately swappable local stubs;
production OAuth/email/tracker integrations remain future work. Profile storage
is local and single-user, the web app has no production authentication, and
application submission is intentionally out of scope. These boundaries are
documented product decisions, not hidden omissions.
