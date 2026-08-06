"""REPL for ApplyAgent.

Commands:  /apply <url>   run the workflow
           /screen <url> <url> …
                          bulk-screen postings WITHOUT drafting: each gets its
                          own isolated sub-agent + deterministic score, and is
                          recorded as shortlisted or flagged (ONE batch approval)
           /list          list tracker entries (⚑ = draft stale after a profile change)
           /docs <id>     show the draft/documents for an entry
           /stale         list drafts flagged stale by a profile change
           /refresh <id>  rebuild a stale draft against the CURRENT profile
                          (re-scores + re-gathers evidence; old draft is archived)
           /refresh all   bulk-refresh every stale draft (ONE approval for the
                          batch; results land as pending_review — review each)
           /profile       show the stored profile summary (edit it in the web GUI)
           /help          this help
           /quit          exit

On startup it PREFLIGHTS the LLM endpoint and every enabled MCP server (a live
check, not a cached tool list) and fails with an actionable message if anything
is down. Tool validation and fetch errors are surfaced without crashing the REPL.
"""
from __future__ import annotations

import asyncio

from config import load_config
from app.agents import Agent, build_agents
from app.approvals import ApprovalGate
from app.llm import LLMClient
from app.logging_conf import AuditLogger
from app.mcp_manager import MCPManager
from app.orchestrator import Orchestrator

BANNER = r"""
  ApplyAgent — custom MCP client (course core)
  type /help for commands. A human confirms every write; nothing is auto-submitted.
"""


async def _cmd_list(tracker: Agent) -> None:
    data = await tracker.call("tracker_list_entries", {})
    entries = (data or {}).get("entries", []) if isinstance(data, dict) else []
    if not entries:
        print("  (no entries yet)")
        return
    for e in entries:
        score = e.get("score")
        score_s = f"{score:.0%}" if isinstance(score, (int, float)) else "—"
        stale = "  ⚑ STALE (profile changed — /refresh)" if e.get("needs_update") else ""
        print(f"  {e.get('entry_id')}  [{e.get('status')}]  {score_s}  {e.get('job_url')}{stale}")


async def _cmd_profile(profile: Agent) -> None:
    data = await profile.call("profile_get_profile", {})
    if not isinstance(data, dict) or data.get("error"):
        print(f"  {data.get('error', 'could not load profile') if isinstance(data, dict) else 'could not load profile'}")
        return
    prof = data.get("profile", {}) or {}
    p = prof.get("personal", {}) or {}
    meta = data.get("meta", {}) or {}
    print(f"  Name      : {p.get('name') or '(not set)'}")
    print(f"  Email     : {p.get('email') or '(not set)'}")
    print(f"  Location  : {p.get('location') or '—'}")
    print(f"  Experience: {len(prof.get('experience', []))} entries · "
          f"Education: {len(prof.get('education', []))} · "
          f"Projects: {len(prof.get('projects', []))} · "
          f"Skills: {len(prof.get('skills', []))} · "
          f"Interests: {len(p.get('interests', []))}")
    print(f"  ATS meta  : {meta.get('total_years_experience')}y experience, "
          f"degree={meta.get('highest_degree') or '?'}, seniority={meta.get('seniority_level') or '?'}")
    print(f"  KB chunks : {data.get('kb_chunks')}")
    print("  (edit the profile in the web GUI:  uv run python -m web.server)")


async def _cmd_docs(tracker: Agent, eid: str) -> None:
    data = await tracker.call("tracker_get_documents", {"entry_id": eid})
    if not isinstance(data, dict) or data.get("error"):
        print(f"  {data.get('error', 'not found') if isinstance(data, dict) else 'not found'}")
        return
    docs = data.get("documents", {}) or {}
    if not docs:
        print("  (no documents on this entry)")
        return
    for k, v in docs.items():
        print(f"\n===== {k} =====\n{v}")


async def amain() -> int:
    try:
        cfg = load_config()
    except Exception as e:  # noqa: BLE001
        print(f"Config error: {e}")
        return 2

    logger = AuditLogger(cfg.log_file)
    approvals = ApprovalGate(cfg.write_prefixes, cfg.read_prefixes, cfg.auto_approve)
    llm = LLMClient(cfg.llm_base_url, cfg.llm_api_key,
                    cfg.llm_models or cfg.llm_model, logger=logger)

    # --- preflight the LLM endpoint ---
    print(f"Preflight: LLM {cfg.llm_model} @ {cfg.llm_base_url} …", end=" ")
    try:
        await asyncio.to_thread(llm.preflight)
        print("ok")
    except Exception as e:  # noqa: BLE001
        print("FAILED")
        print(f"  Cannot reach the LLM: {e}\n"
              f"  Check LLM_BASE_URL / LLM_API_KEY / LLM_MODEL in .env "
              f"(is your endpoint running and serving '{cfg.llm_model}'?).")
        return 1

    async with MCPManager(cfg.registry, cfg.root) as manager:
        # --- preflight every enabled MCP server (live check) ---
        print("Preflight: MCP servers …", end=" ")
        try:
            connected = await manager.connect_and_verify()
        except Exception as e:  # noqa: BLE001
            print("FAILED")
            print(e)
            return 1
        await manager.aggregate_tools()
        print(f"ok — connected {connected}; {len(manager.tools)} tools "
              f"({', '.join(t['function']['name'] for t in manager.tools)})")

        agents = build_agents(cfg, manager, llm, approvals, logger)
        orch = Orchestrator(cfg, manager, agents, llm, logger)

        print(BANNER)
        while True:
            try:
                line = input("applyagent> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not line:
                continue
            cmd, _, arg = line.partition(" ")
            cmd, arg = cmd.lower(), arg.strip()

            if cmd in ("/quit", "/exit", "/q"):
                break
            elif cmd in ("/help", "/h", "/?"):
                print(__doc__)
            elif cmd == "/apply":
                if not arg:
                    print("usage: /apply <url>")
                    continue
                try:
                    await orch.apply(arg)
                except Exception as e:  # noqa: BLE001 — never let the REPL die
                    logger.error(f"/apply crashed: {e}")
                    print(f"✗ Error: {e}")
            elif cmd == "/list":
                await _cmd_list(agents["tracker"])
            elif cmd == "/profile":
                await _cmd_profile(agents["profile"])
            elif cmd == "/docs":
                if not arg:
                    print("usage: /docs <entry_id>")
                    continue
                await _cmd_docs(agents["tracker"], arg)
            elif cmd == "/screen":
                urls = arg.split()
                if not urls:
                    print("usage: /screen <url> <url> …")
                    continue
                decision = approvals.approve_batch(
                    f"Bulk-screen {len(urls)} posting(s) — fetch + deterministic fit score,\n"
                    "each in its own isolated sub-agent; record every result in the tracker\n"
                    "as shortlisted or flagged. NO drafts are produced (draft later with\n"
                    "/apply on the shortlist). ~1 small LLM call per posting.\n"
                    + "\n".join(f"  {u}" for u in urls))
                if not decision.allowed:
                    print("✗ Screening declined — nothing recorded.")
                    continue
                def show_screen(r):
                    if not r.get("ok"):
                        print(f"  ✗ {r['url']}  {r.get('error')}")
                    elif r.get("score") is None:
                        print(f"  ⚑ {r.get('entry_id')}  [unreachable]  {r['url']}")
                    else:
                        mark = "★" if r["status"] == "shortlisted" else "⚑"
                        print(f"  {mark} {r.get('entry_id')}  [{r['status']}]  {r['score']:.0%}  "
                              f"{r.get('company') or '?'} — {r.get('position') or '?'}")
                try:
                    with approvals.batch():  # the batch was approved as a whole above
                        res = await orch.screen(urls, on_progress=show_screen)
                    print(f"→ Screened {res['count']}: {res['shortlisted']} shortlisted, "
                          f"{res['flagged']} flagged. Draft the keepers with /apply <url>.")
                except ValueError as e:
                    print(f"✗ {e}")
                except Exception as e:  # noqa: BLE001 — never let the REPL die
                    logger.error(f"/screen crashed: {e}")
                    print(f"✗ Error: {e}")
            elif cmd == "/stale":
                stale = await orch.list_stale()
                if not stale:
                    print("  (no stale drafts — profile changes flag them here)")
                for e in stale:
                    print(f"  {e.get('entry_id')}  [{e.get('status')}]  profile v{e.get('profile_version')}  {e.get('job_url')}")
            elif cmd == "/refresh" and arg.lower() == "all":
                stale = await orch.list_stale()
                if not stale:
                    print("  (no stale drafts to refresh)")
                    continue
                listing = "\n".join(f"  {e.get('entry_id')}  {e.get('job_url')}" for e in stale)
                decision = approvals.approve_batch(
                    f"Bulk refresh {len(stale)} stale draft(s) against the CURRENT profile:\n"
                    f"{listing}\n"
                    f"Old drafts are archived as versions; results land as PENDING_REVIEW\n"
                    f"(review each before submitting). Costs 2–4 LLM calls per entry, "
                    f"depending on whether repair is needed.")
                if not decision.allowed:
                    print("✗ Bulk refresh declined — nothing changed.")
                    continue
                def show(r):
                    if r.get("ok"):
                        extra = "  ⚠ now below fit threshold" if r.get("below_threshold") else ""
                        print(f"  ✓ {r['entry_id']}  fit {r['score']:.0%} ({r['rating']}){extra}")
                    else:
                        print(f"  ✗ {r.get('entry_id')}  {r.get('error', 'declined')}")
                try:
                    with approvals.batch():  # the batch was approved as a whole above
                        res = await orch.refresh_all_stale(on_progress=show)
                    print(f"→ Refreshed {res['refreshed']}/{res['count']} — check them with /docs <id>.")
                except Exception as e:  # noqa: BLE001 — never let the REPL die
                    logger.error(f"/refresh all crashed: {e}")
                    print(f"✗ Error: {e}")
            elif cmd == "/refresh":
                if not arg:
                    print("usage: /refresh <entry_id> | /refresh all")
                    continue
                try:
                    # The console y/N on the tracker write is the human gate. A
                    # refresh requests ready_to_submit, but the orchestrator
                    # falls back to pending_review if its final audit is weak.
                    res = await orch.refresh_entry(
                        arg, status_after="ready_to_submit",
                        on_stage=lambda _n, m: print(f"→ {m}"))
                    if res.get("status") == "declined":
                        print("✗ Refresh declined — the old draft is unchanged.")
                    else:
                        line = f"✓ {res['entry_id']} refreshed (profile v{res['profile_version']}) — fit {res['score']:.0%} ({res['rating']})"
                        if res.get("below_threshold"):
                            line += "  ⚠ now below the fit threshold"
                        if not res.get("review_pass", True):
                            line += "  ⚠ reviewer gate failed; left pending review"
                        print(line)
                except ValueError as e:
                    print(f"✗ {e}")
                except Exception as e:  # noqa: BLE001 — never let the REPL die
                    logger.error(f"/refresh crashed: {e}")
                    print(f"✗ Error: {e}")
            else:
                print(f"unknown command {cmd!r} — try /help")

    print("bye.")
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(amain()))


if __name__ == "__main__":
    main()
