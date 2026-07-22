"""Transport-level integration tests for the custom MCP client.

Unlike the focused unit suite, these tests launch the real stdio MCP servers,
perform protocol discovery through ``MCPManager``, and route calls through the
same least-privilege agents and approval gate used by the CLI and web app.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "applyagent-client"
sys.path.insert(0, str(CLIENT))

from app.agents import build_agents  # noqa: E402
from app.approvals import ApprovalGate  # noqa: E402
from app.mcp_manager import MCPManager  # noqa: E402


class _Logger:
    """Small in-memory audit sink; subprocess transport remains completely real."""

    def __init__(self):
        self.calls = []
        self.results = []
        self.warnings = []

    def log_call(self, agent, tool, args, approved, reason):
        self.calls.append((agent, tool, args, approved, reason))

    def log_result(self, agent, tool, data):
        self.results.append((agent, tool, data))

    def warning(self, message):
        self.warnings.append(message)


def _registry(*names: str) -> dict:
    entries = {
        "tracker": {
            "transport": "stdio",
            "command": "python",
            "args": ["servers/tracker_stub.py"],
            "enabled": True,
        },
        "email": {
            "transport": "stdio",
            "command": "python",
            "args": ["servers/email_stub.py"],
            "enabled": True,
        },
    }
    return {name: entries[name] for name in names}


def _agents(manager, approvals, logger):
    cfg = type("Config", (), {"root": CLIENT})()
    return build_agents(cfg, manager, llm=None, approvals=approvals, logger=logger)


class MCPTransportIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_stdio_servers_are_namespaced_and_least_privileged(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = _registry("tracker", "email")
            registry["tracker"]["env"] = {
                "TRACKER_DB": str(Path(tmp) / "tracker.json")}
            registry["email"]["env"] = {
                "EMAIL_DB": str(Path(tmp) / "email.json")}
            logger = _Logger()
            approvals = ApprovalGate(
                ("create_", "update_", "delete_", "mark_"),
                ("fetch_", "score_", "query_", "get_", "list_", "read_"),
                auto_approve=True,
            )
            async with MCPManager(registry, CLIENT) as manager:
                connected = await manager.connect_and_verify()
                await manager.aggregate_tools()
                agents = _agents(manager, approvals, logger)

                self.assertEqual(["tracker", "email"], connected)
                self.assertIn("tracker_create_entry", manager.tool_map)
                self.assertIn("email_list_messages", manager.tool_map)

                created = await agents["tracker"].call("tracker_create_entry", {
                    "job_url": "https://careers.example.test/jobs/42",
                    "company": "Example",
                    "position": "Data Engineer",
                    "status": "flagged",
                    "reason": "integration fixture",
                    "documents": {},
                })
                listed = await agents["tracker"].call("tracker_list_entries", {})
                inbox = await agents["email"].call(
                    "email_list_messages", {"only_unread": True})
                denied = await agents["email"].call("tracker_list_entries", {})

            self.assertEqual("app-0001", created["entry_id"])
            self.assertEqual(1, listed["count"])
            self.assertGreaterEqual(inbox["count"], 1)
            self.assertIn("least-privilege", denied["error"])
            self.assertTrue(any(call[1] == "tracker_create_entry" for call in logger.calls))

    async def test_declined_human_write_never_reaches_real_tracker_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = _registry("tracker")
            registry["tracker"]["env"] = {
                "TRACKER_DB": str(Path(tmp) / "tracker.json")}
            logger = _Logger()
            approvals = ApprovalGate(
                ("create_", "update_", "delete_", "mark_"),
                ("fetch_", "score_", "query_", "get_", "list_", "read_"),
                auto_approve=False,
                prompt_fn=lambda _prompt: "n",
                out=lambda _message: None,
            )
            async with MCPManager(registry, CLIENT) as manager:
                await manager.connect_and_verify()
                await manager.aggregate_tools()
                tracker = _agents(manager, approvals, logger)["tracker"]

                denied = await tracker.call("tracker_create_entry", {
                    "job_url": "https://careers.example.test/jobs/denied",
                    "status": "flagged",
                    "documents": {},
                })
                listed = await tracker.call("tracker_list_entries", {})

            self.assertTrue(denied["denied"])
            self.assertEqual(0, listed["count"])
            self.assertFalse(any(
                result[1] == "tracker_create_entry" for result in logger.results))


if __name__ == "__main__":
    unittest.main()
