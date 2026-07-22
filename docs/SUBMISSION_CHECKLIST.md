# ApplyAgent Assignment Submission Checklist

## Required deliverables

- [x] Topic, author/team, and abstract (`README.md` and final report)
- [x] Specialized custom-client workspace plan
- [x] Planner, Executor, and Reviewer coordination
- [x] Client source code and four-server MCP registry
- [x] User/project/model settings and enabled-server configuration
- [x] Instruction files, reusable skill, MCP prompts, and MCP resource
- [x] Per-agent tool permissions and fail-closed approval rules
- [x] Logging configuration and sanitized sample log
- [x] Error-handling strategy
- [x] Unit and real-transport integration tests
- [x] Exported session proving Project 1 profile MCP operation
- [x] Client comparison using current official documentation
- [x] Final DOCX visually verified (12 pages; render inspection + preset audit)
- [x] Final PDF visually verified (Poppler render; Letter; 12 pages)
- [x] Git commit and push verified (`main`, commit `118d626`)

## Verification commands

```bash
applyagent-client/.venv/bin/python -m unittest discover -s tests -p 'test_hardening.py' -v
applyagent-client/.venv/bin/python -m unittest discover -s tests -p 'test_mcp_integration.py' -v
server-profile/.venv/bin/python -m unittest discover -s tests -p 'test_profile_scoring.py' -v
```

Expected result: **58 tests passed** (52 + 2 + 4).

To regenerate sanitized MCP proof evidence after starting Ollama and the profile
server:

```bash
cd server-profile && uv run python profile_server.py
# in another terminal, from the repository root:
applyagent-client/.venv/bin/python scripts/export_mcp_session.py
```

## Submission files

- `ApplyAgent - Multi-Agent MCP Client Workspace.docx`
- `output/pdf/ApplyAgent - Multi-Agent MCP Client Workspace.pdf`
- `docs/ApplyAgent_Multi-Agent_MCP_Client_Workspace_Plan.md`
- `docs/evidence/exported-mcp-session.json`
- `docs/evidence/sample-audit.log`
- Repository: https://github.com/bon222/apply-agent
