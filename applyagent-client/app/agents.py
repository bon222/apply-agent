"""Agents with least-privilege tool access.

An Agent loads its role instruction (system prompt) and an allow-list of tool
globs. It is *technically unable* to call anything outside that list: the guard
lives in the executor that both call() and run() go through, and the LLM only
ever sees its allowed subset of tools. Every call also passes the approval gate
and is written to the audit log.
"""
from __future__ import annotations

import fnmatch
from pathlib import Path


class Agent:
    def __init__(self, name, instruction, allowed_tools, manager, llm, approvals, logger):
        self.name = name
        self.instruction = instruction
        self.allowed_tools = list(allowed_tools)
        self.manager = manager
        self.llm = llm
        self.approvals = approvals
        self.logger = logger

    def _allowed(self, namespaced: str) -> bool:
        return any(fnmatch.fnmatch(namespaced, pat) for pat in self.allowed_tools)

    def _visible_tools(self) -> list:
        return [t for t in self.manager.tools if self._allowed(t["function"]["name"])]

    async def _execute(self, namespaced: str, args: dict, summary: str | None = None):
        # 1) least privilege — hard stop before anything else.
        if not self._allowed(namespaced):
            msg = f"[least-privilege] agent '{self.name}' may not call '{namespaced}'"
            self.logger.warning(msg)
            return {"error": msg}

        _server, raw = self.manager.tool_map.get(namespaced, (None, namespaced))
        # 2) human-in-the-loop gate (writes only).
        decision = self.approvals.check(raw, namespaced, args, summary)
        self.logger.log_call(self.name, namespaced, args, decision.allowed, decision.reason)
        if not decision.allowed:
            return {"error": f"operation '{namespaced}' denied: {decision.reason}", "denied": True}

        # 3) route through the manager and unwrap the result.
        result = await self.manager.call_tool(namespaced, args)
        data = self.manager.extract(result)
        self.logger.log_result(self.name, namespaced, data)
        return data

    async def call(self, namespaced: str, args: dict, summary: str | None = None):
        """Deterministic, orchestrator-driven tool call (still guarded + logged)."""
        return await self._execute(namespaced, args, summary=summary)

    async def run(self, task: str, max_turns: int = 8) -> str:
        """LLM reasoning step restricted to this agent's tools (auto tool-loop).

        `max_turns` bounds the tool loop. Capable models will happily spend the
        full budget re-deriving context they were already given, which costs a
        round-trip each and, on a metered endpoint, quickly runs into rate
        limits — so callers that supply the evidence up front should lower it.
        """
        messages = [
            {"role": "system", "content": self.instruction},
            {"role": "user", "content": task},
        ]
        return await self.llm.chat_with_tools(
            messages, self._visible_tools(), self._execute, max_turns=max_turns)

    def spawn(self, name: str) -> "Agent":
        """A fresh SUB-AGENT with this agent's role and allow-list but no shared
        conversational state. Bulk workflows spawn one per job so unrelated
        postings can never bleed into each other's inference — every posting is
        judged in its own isolated context. Same guards apply: least-privilege
        allow-list, approval gate, audit log (calls appear under the new name)."""
        return Agent(
            name=name,
            instruction=self.instruction,
            allowed_tools=self.allowed_tools,
            manager=self.manager,
            llm=self.llm,
            approvals=self.approvals,
            logger=self.logger,
        )


# Executor/Reviewer role → (instruction file, allow-list of tool globs).
# The deterministic Orchestrator is the Planner/Main Agent and intentionally has
# no MCP tools. These specialists are the Executors, except `reviewer`, which is
# the independent Reviewer Agent. Least privilege is enforced per call here.
# Shared wiring: both the CLI (app.cli) and the web GUI (web.server) build their
# agents from here, so the two front-ends stay identical and neither depends on
# the other.
AGENT_SPECS = {
    "fit": ("fit_agent.md", [
        "jobs_fetch_job_posting",
        "profile_score_job_fit",
        "profile_query_profile",
        "profile_assess_skill_requirements",
    ]),
    "reviewer": ("reviewer_agent.md", ["profile_query_profile"]),
    "profile": ("profile_agent.md", [
        "profile_get_profile",
        "profile_update_profile",   # a WRITE — always passes the approval gate
    ]),
    "tracker": ("tracker_agent.md", ["tracker_*"]),
    # Read-only inbox access. Driven ONLY via .call() by the orchestrator — the
    # classifying LLM never gets these tools, so an injected email body can't act.
    "email": ("email_agent.md", [
        "email_list_messages",
        "email_get_message",
        "email_mark_read",
    ]),
}


def _load_instruction(root: Path, filename: str) -> str:
    path = root / "instructions" / filename
    return path.read_text(encoding="utf-8") if path.exists() else ""


def build_agents(cfg, manager, llm, approvals, logger) -> dict:
    """Construct the five least-privilege agents from AGENT_SPECS."""
    agents = {}
    for name, (fname, allow) in AGENT_SPECS.items():
        agents[name] = Agent(
            name=name,
            instruction=_load_instruction(cfg.root, fname),
            allowed_tools=allow,
            manager=manager,
            llm=llm,
            approvals=approvals,
            logger=logger,
        )
    return agents
