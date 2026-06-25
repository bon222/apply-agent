# ApplyAgent

A local-first, MCP-based system that helps a candidate apply for jobs: retrieve
profile evidence, score fit against a posting (ATS-style), and assemble grounded
drafting/review instructions for a host LLM — all running on the user's machine,
no cloud APIs and no profile data leaving the device.

The system is built as a set of MCP servers, each a self-contained piece of the
pipeline.

## Servers

| Server | Folder | Role |
|--------|--------|------|
| **Server 1 — Profile & Fit** | [`server1-profile-fit/`](server1-profile-fit/) | Read-only profile retrieval, ATS-style job-fit scoring, and CV-drafting/review prompts. FastMCP over streamable HTTP. |

_More servers will be added here as the pipeline grows._

## Design principles

- **Local-only.** Embeddings run on-device via Ollama; profile PII never leaves
  the machine. Network access is confined to fetching public job postings.
- **MCP component discipline.** Tools perform a task and return information;
  resources return information only; prompts return instruction strings for the
  host LLM to act on — they never call an LLM themselves.
- **Grounded, not generative.** Outputs are tied to retrieved profile evidence;
  the system coaches and assembles rather than fabricating.

See each server's own `README.md` for setup and usage.
