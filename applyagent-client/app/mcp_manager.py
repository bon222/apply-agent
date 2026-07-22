"""MCP connection manager: the self-made client engine.

Connects to every enabled server in the registry (http + stdio), aggregates
their tools under a `<server>_<tool>` namespace, and routes a namespaced call
back to (connection, raw tool name). Also fetches prompts and reads resources —
recall a *prompt* returns an instruction string for OUR LLM to run; the server
never calls an LLM (spec: prompt-vs-tool distinction).
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from contextlib import AsyncExitStack
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client


class MCPManager:
    def __init__(self, registry: dict, base_dir: Path):
        self.registry = registry
        self.base_dir = Path(base_dir)
        self._stack = AsyncExitStack()
        # A ClientSession multiplexes one stream, so serialize calls — the web UI
        # can otherwise fire overlapping requests (a background run + a list poll).
        self._lock = asyncio.Lock()
        self.sessions: dict[str, ClientSession] = {}
        # namespaced name -> (server_name, raw_tool_name)
        self.tool_map: dict[str, tuple[str, str]] = {}
        # OpenAI-compatible function tool specs (namespaced)
        self.tools: list[dict] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self._stack.aclose()

    # -- connection ------------------------------------------------------------
    async def _open_session(self, name: str, entry: dict) -> ClientSession:
        transport = entry.get("transport")
        if transport == "http":
            url = entry["url"]
            read, write, _ = await self._stack.enter_async_context(streamablehttp_client(url))
        elif transport == "stdio":
            command = entry["command"]
            # Use the current interpreter for a bare "python" so the stub runs in
            # this venv rather than a random system Python.
            if command in ("python", "python3"):
                command = sys.executable
            args = [str((self.base_dir / a).resolve()) if a.endswith(".py") else a
                    for a in entry.get("args", [])]
            configured_env = entry.get("env")
            if configured_env is not None and not isinstance(configured_env, dict):
                raise ValueError(f"server '{name}': stdio env must be an object")
            # The SDK's default environment is intentionally minimal and omits
            # app-specific variables such as TRACKER_DB. A registry entry may
            # add/override explicit variables without losing PATH or the parent
            # process environment. This is especially useful for isolated tests.
            env = ({**os.environ, **{str(k): str(v) for k, v in configured_env.items()}}
                   if configured_env is not None else None)
            params = StdioServerParameters(
                command=command, args=args, cwd=str(self.base_dir), env=env)
            read, write = await self._stack.enter_async_context(stdio_client(params))
        else:
            raise ValueError(f"server '{name}': unknown transport {transport!r}")

        session = await self._stack.enter_async_context(ClientSession(read, write))
        await session.initialize()
        return session

    async def connect_and_verify(self) -> list[str]:
        """Connect every enabled server and do a LIVE list_tools round-trip.

        A cached/failed discovery is not "connected" — the live call is the real
        check. Raises RuntimeError with an actionable message per failed server.
        """
        errors: list[str] = []
        connected: list[str] = []
        for name, entry in self.registry.items():
            if not entry.get("enabled", True):
                continue
            try:
                session = await self._open_session(name, entry)
                await session.list_tools()  # live liveness check, not a cached list
                self.sessions[name] = session
                connected.append(name)
            except Exception as e:  # noqa: BLE001 — surface any connect failure clearly
                errors.append(self._connect_hint(name, entry, e))
        if errors:
            raise RuntimeError("Could not connect to MCP server(s):\n" + "\n".join(errors))
        return connected

    @staticmethod
    def _connect_hint(name: str, entry: dict, err: Exception) -> str:
        if entry.get("transport") == "http":
            how = (f"  - '{name}' (http {entry.get('url')}): {err}\n"
                   f"    Start the profile server:  cd server-profile && uv run python profile_server.py\n"
                   f"    (also needs Ollama on :11434 for the profile KB embeddings)")
        else:
            how = (f"  - '{name}' (stdio {entry.get('command')} {entry.get('args')}): {err}\n"
                   f"    Check the command/path in mcp_servers.json.")
        return how

    # -- tool aggregation + routing -------------------------------------------
    async def aggregate_tools(self) -> None:
        self.tools = []
        self.tool_map = {}
        for name, session in self.sessions.items():
            resp = await session.list_tools()
            for tool in resp.tools:
                namespaced = f"{name}_{tool.name}"  # <server>_<tool> namespacing (mandatory)
                self.tool_map[namespaced] = (name, tool.name)
                self.tools.append({
                    "type": "function",
                    "function": {
                        "name": namespaced,
                        "description": tool.description or "",
                        "parameters": tool.inputSchema or {"type": "object", "properties": {}},
                    },
                })

    async def call_tool(self, namespaced: str, args: dict):
        if namespaced not in self.tool_map:
            raise KeyError(f"unknown tool '{namespaced}'")
        server_name, raw = self.tool_map[namespaced]
        session = self.sessions[server_name]
        async with self._lock:
            return await session.call_tool(raw, args)

    @staticmethod
    def extract(result) -> object:
        """Turn a CallToolResult into a plain Python value (dict for our tools)."""
        if getattr(result, "isError", False):
            texts = [getattr(c, "text", "") for c in (result.content or [])]
            raise RuntimeError("; ".join(t for t in texts if t) or "tool error")
        sc = getattr(result, "structuredContent", None)
        if sc is not None:
            # FastMCP sometimes wraps a non-object return as {"result": ...}.
            if isinstance(sc, dict) and set(sc.keys()) == {"result"}:
                return sc["result"]
            return sc
        texts = [getattr(c, "text", "") for c in (result.content or [])]
        joined = "\n".join(t for t in texts if t)
        try:
            return json.loads(joined)
        except (ValueError, TypeError):
            return joined

    # -- prompts & resources ---------------------------------------------------
    async def get_prompt(self, server_name: str, prompt_name: str, args: dict) -> str:
        """Fetch a server prompt and flatten it to the instruction string our LLM runs."""
        session = self.sessions[server_name]
        async with self._lock:
            result = await session.get_prompt(prompt_name, args)
        parts = []
        for m in result.messages:
            c = m.content
            if getattr(c, "text", None):
                parts.append(c.text)
        return "\n".join(parts)

    async def read_resource(self, server_name: str, uri: str) -> str:
        session = self.sessions[server_name]
        async with self._lock:
            result = await session.read_resource(uri)
        parts = []
        for c in result.contents:
            if getattr(c, "text", None):
                parts.append(c.text)
        return "\n".join(parts)
