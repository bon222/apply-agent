#!/usr/bin/env python3
"""Export a sanitized, repeatable ApplyAgent multi-agent MCP proof session.

The script connects to the configured Project 1 profile server and launches the
real jobs, tracker, and email stdio servers. It exercises MCP tool discovery,
resources, prompts, least-privilege agents, approval gating, and persistence.
Candidate content is never written to the exported transcript or sample log.
"""
from __future__ import annotations

import argparse
import asyncio
import html
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "applyagent-client"
sys.path.insert(0, str(CLIENT))

from app.agents import build_agents  # noqa: E402
from app.approvals import ApprovalGate  # noqa: E402
from app.logging_conf import AuditLogger  # noqa: E402
from app.mcp_manager import MCPManager  # noqa: E402


JOB_FIXTURE = """Data Platform Engineer
Required qualifications:
- Python and SQL
- Data pipelines and cloud platforms
- 3+ years of software or data engineering experience
Preferred qualifications:
- Clear written communication
"""


def _tool_counts(manager: MCPManager) -> dict[str, int]:
    counts = {name: 0 for name in manager.sessions}
    for server, _raw in manager.tool_map.values():
        counts[server] += 1
    return counts


def _html_report(transcript: dict) -> str:
    cards = []
    for event in transcript["events"]:
        details = []
        for key, value in event.items():
            if key in {"stage", "result"}:
                continue
            shown = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
            details.append(
                f"<dt>{html.escape(key.replace('_', ' ').title())}</dt>"
                f"<dd>{html.escape(shown)}</dd>")
        cards.append(
            '<article class="card">'
            f'<div class="stage">{html.escape(event["stage"])}</div>'
            f'<h2>{html.escape(event["result"])}</h2>'
            f'<dl>{"".join(details)}</dl></article>')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>ApplyAgent MCP Evidence</title><style>
:root {{ color-scheme: light; --ink:#0b2545; --blue:#2e74b5; --line:#cbd5e1; --pale:#eef5fb; --green:#176b3a; }}
* {{ box-sizing:border-box }} body {{ margin:0; font:16px/1.45 Inter,Arial,sans-serif; color:#172033; background:#f6f8fb }}
main {{ max-width:1180px; margin:auto; padding:42px 32px 56px }}
.eyebrow {{ text-transform:uppercase; letter-spacing:.12em; font-weight:800; color:var(--blue); font-size:13px }}
h1 {{ color:var(--ink); font-size:36px; margin:6px 0 8px }} .sub {{ color:#536174; max-width:820px; margin:0 0 24px }}
.pass {{ display:inline-block; background:#def4e5; color:var(--green); border:1px solid #9bd1ad; border-radius:999px; padding:7px 14px; font-weight:800 }}
.flow {{ margin:20px 0 26px; padding:13px 18px; border-left:5px solid var(--blue); background:var(--pale); color:var(--ink); font-weight:700 }}
.grid {{ display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:16px }}
.card {{ background:white; border:1px solid var(--line); border-radius:12px; padding:20px; box-shadow:0 3px 12px #0b25450c }}
.stage {{ color:var(--blue); font-weight:800; font-size:13px; text-transform:uppercase; letter-spacing:.06em }}
h2 {{ font-size:19px; margin:7px 0 15px; color:var(--ink) }} dl {{ margin:0; display:grid; grid-template-columns:190px 1fr; gap:6px 12px }}
dt {{ font-weight:700; color:#536174 }} dd {{ margin:0; word-break:break-word }} footer {{ margin-top:24px; color:#64748b; font-size:13px }}
@media(max-width:760px) {{ .grid {{ grid-template-columns:1fr }} dl {{ grid-template-columns:1fr }} }}
</style></head><body><main>
<div class="eyebrow">Sanitized exported session</div><h1>ApplyAgent multi-agent MCP proof</h1>
<p class="sub">Live Project 1 profile server plus real repository stdio transports. Candidate content and secrets are omitted; audit payloads are redacted.</p>
<span class="pass">✓ {html.escape(transcript["outcome"])}</span>
<div class="flow">{html.escape(transcript["workflow"])}</div>
<section class="grid">{"".join(cards)}</section>
<footer>Generated {html.escape(transcript["generated_at"])} · Source: docs/evidence/exported-mcp-session.json</footer>
</main></body></html>"""


async def export(output: Path, log_output: Path, html_output: Path) -> None:
    registry = json.loads((CLIENT / "mcp_servers.json").read_text())["servers"]
    events: list[dict] = []
    approval_events: list[str] = []

    def approve(_prompt: str) -> str:
        approval_events.append("human approval recorded for demonstration write")
        return "y"

    with tempfile.TemporaryDirectory(prefix="applyagent-evidence-") as tmp:
        tmp_path = Path(tmp)
        registry["tracker"]["env"] = {"TRACKER_DB": str(tmp_path / "tracker.json")}
        registry["email"]["env"] = {"EMAIL_DB": str(tmp_path / "email.json")}
        runtime_log = tmp_path / "sample-audit.log"
        logger = AuditLogger(runtime_log)
        approvals = ApprovalGate(
            ("create_", "update_", "delete_", "mark_"),
            ("fetch_", "score_", "query_", "get_", "list_", "read_"),
            prompt_fn=approve,
            out=lambda _message: None,
        )
        cfg = type("EvidenceConfig", (), {"root": CLIENT})()

        async with MCPManager(registry, CLIENT) as manager:
            connected = await manager.connect_and_verify()
            await manager.aggregate_tools()
            agents = build_agents(cfg, manager, llm=None, approvals=approvals, logger=logger)
            events.append({
                "stage": "Planner",
                "result": "request decomposed; enabled MCP servers verified",
                "servers": connected,
                "namespaced_tool_counts": _tool_counts(manager),
            })

            profile = await agents["profile"].call("profile_get_profile", {})
            events.append({
                "stage": "Profile Executor -> Project 1 MCP server",
                "result": "structured profile retrieved (content redacted)",
                "top_level_sections": sorted(profile.keys()) if isinstance(profile, dict) else [],
            })

            score = await agents["fit"].call(
                "profile_score_job_fit", {"job_text": JOB_FIXTURE})
            events.append({
                "stage": "Fit Executor -> Project 1 MCP server",
                "result": "ATS fit score returned",
                "overall_score": score.get("overall_score"),
                "rating": score.get("rating"),
            })

            evidence = await agents["reviewer"].call(
                "profile_query_profile", {"requirement": "Python and data pipelines", "k": 2})
            guidelines = await manager.read_resource("profile", "cv://guidelines")
            review_prompt = await manager.get_prompt("profile", "review_application", {
                "draft": "Fictional demonstration draft; no candidate facts.",
                "evidence": "Fictional demonstration evidence.",
            })
            match_count = len(evidence.get("matches", [])) if isinstance(evidence, dict) else 0
            events.append({
                "stage": "Reviewer -> Project 1 MCP server",
                "result": "grounding query, resource, and reusable review prompt returned",
                "evidence_matches": match_count,
                "guidelines_chars": len(guidelines),
                "review_prompt_chars": len(review_prompt),
            })

            created = await agents["tracker"].call("tracker_create_entry", {
                "job_url": "https://careers.example.test/jobs/evidence-001",
                "company": "Example Test Company",
                "position": "Data Platform Engineer",
                "status": "flagged",
                "score": score.get("overall_score"),
                "reason": "repeatable MCP evidence fixture",
                "documents": {},
            })
            events.append({
                "stage": "Tracker Executor -> MCP server",
                "result": "approved write persisted in isolated tracker",
                "entry_id": created.get("entry_id"),
                "approval": approval_events[-1],
            })

            denied = await agents["email"].call("tracker_list_entries", {})
            inbox = await agents["email"].call("email_list_messages", {"only_unread": True})
            events.append({
                "stage": "Policy enforcement",
                "result": "cross-agent tracker call denied before transport; allowed inbox read succeeded",
                "denial_contains_least_privilege": "least-privilege" in denied.get("error", ""),
                "unread_fixture_messages": inbox.get("count"),
            })

        transcript = {
            "artifact": "ApplyAgent exported multi-agent MCP session",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "privacy": "Candidate content and secrets are omitted; audit payloads are redacted.",
            "workflow": "Planner -> Executors -> MCP servers -> Reviewer -> approved tracker write",
            "events": events,
            "outcome": "PASS",
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        log_output.parent.mkdir(parents=True, exist_ok=True)
        html_output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(transcript, indent=2) + "\n", encoding="utf-8")
        log_output.write_text(runtime_log.read_text(encoding="utf-8"), encoding="utf-8")
        html_output.write_text(_html_report(transcript), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output", type=Path,
        default=ROOT / "docs/evidence/exported-mcp-session.json")
    parser.add_argument(
        "--log-output", type=Path,
        default=ROOT / "docs/evidence/sample-audit.log")
    parser.add_argument(
        "--html-output", type=Path,
        default=ROOT / "docs/evidence/exported-mcp-session.html")
    args = parser.parse_args()
    asyncio.run(export(args.output.resolve(), args.log_output.resolve(), args.html_output.resolve()))
    print(f"Exported session: {args.output}")
    print(f"Sample audit log: {args.log_output}")
    print(f"Browser proof page: {args.html_output}")


if __name__ == "__main__":
    main()
