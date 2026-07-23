# ApplyAgent

An MCP-based job-application assistant: a custom **MCP client** runs a
multi-agent workflow — fetch a posting, score fit against a local candidate
profile, and (only after human approval) draft and review grounded application
documents — over four MCP servers, each owning one domain of the pipeline.

> Host app → **MCP client** (`applyagent-client/`) → MCP servers. The client
> owns the workflow and control; the servers answer tool/resource/prompt calls.

## Layout

| Component | Folder | Role |
|-----------|--------|------|
| **Client** | [`applyagent-client/`](applyagent-client/) | Custom MCP client: server registry, multi-agent orchestration (least-privilege tool allow-lists), fit gate, bounded reviewer-feedback self-improvement, approval rules, PII-redacted audit log. Bulk workflows: sub-agent-isolated **screening** and stale-draft **refresh** with draft versioning. A web **dashboard** tracks every application, with **email-driven status auto-update** (no-tools classifier + sender authentication). CLI + optional web GUI. |
| **Profile server** | [`server-profile/`](server-profile/) | The candidate/PII domain: structured profile document, local Chroma KB (Ollama embeddings), semantic retrieval, ATS-style fit scoring, CV guidelines resource, draft/review prompts. HTTP `:8001`, no general network access. |
| **Jobs server** | [`server-jobs/`](server-jobs/) | Posting acquisition (`fetch_job_posting`) — the only server allowed online; its output is treated as untrusted. stdio, launched by the client. |
| **Tracker stub** | [`applyagent-client/servers/`](applyagent-client/servers/) | Application-state stub (stdio, JSON-backed): entries, status lifecycle + history, draft versions, stale flag. A real tracker server swaps in via the registry with zero client changes. |
| **Email stub** | [`applyagent-client/servers/`](applyagent-client/servers/) | Read-only inbox stub (stdio, JSON-backed): envelopes with SPF/DKIM/DMARC verdicts + untrusted bodies, for status auto-update. Real Gmail/IMAP swaps in with zero client changes. |

The profile and jobs servers extend the Project 1 profile-fit server (same
scoring methodology), split so the PII-holding server never touches the
network.

## Design principles

- **Local-first PII.** The profile document and its embeddings live on-device
  (Ollama); the profile server does no general network access. The drafting
  LLM is config-driven — any OpenAI-compatible endpoint, local or hosted. Hosted
  endpoints receive profile evidence/job text and matched email content, and require explicit
  acknowledgement.
- **MCP component discipline.** Tools perform a task and return information;
  resources return information only; prompts return instruction strings for
  the client's LLM — servers never call an LLM themselves.
- **Grounded, not generative.** Documents are tied to retrieved profile
  evidence and audited by a reviewer agent for fabrication. A weak or uncertain
  audit triggers one grounded repair and re-review by default; a failed final
  quality/confidence gate cannot be approved.
- **Human in the loop.** Every write passes an approval gate, and nothing is
  ever auto-submitted.

## Run it

See [`applyagent-client/README.md`](applyagent-client/README.md) for full
setup and usage (uv, `.env`, starting the profile server, CLI and web GUI).
