"""OpenAI-compatible LLM wrapper: a single-shot generate() plus the tool-calling
loop that is the heart of the self-made client engine:

    chat(tool_choice="auto") → on tool_call: callTool() → append result as a
    tool message → loop until the model answers.

The OpenAI SDK is synchronous, so calls run in a thread to stay await-friendly.
"""
from __future__ import annotations

import asyncio
import json

from openai import OpenAI


class LLMClient:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 300.0):
        self.model = model
        # A timeout + retries so a stalled local endpoint surfaces as an actionable
        # error instead of hanging the pipeline forever.
        self.client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout, max_retries=1)

    def preflight(self) -> None:
        """Cheap live check that base_url + api_key + model actually work."""
        self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=1,
        )

    async def _create(self, **kwargs):
        return await asyncio.to_thread(self.client.chat.completions.create, **kwargs)

    async def generate(self, prompt: str, system: str | None = None) -> str:
        """One-shot completion (no tools) — used for the builder/draft step."""
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        resp = await self._create(model=self.model, messages=messages)
        return resp.choices[0].message.content or ""

    async def chat_with_tools(self, messages: list, tools: list, tool_executor, max_turns: int = 8) -> str:
        """Run the auto tool-calling loop. `tool_executor(name, args) -> result`
        is supplied by the agent, which enforces its own least-privilege
        allow-list and the approval gate before any call actually runs.
        """
        last = ""
        for _ in range(max_turns):
            resp = await self._create(
                model=self.model,
                messages=messages,
                tools=tools or None,
                tool_choice="auto" if tools else None,
            )
            msg = resp.choices[0].message
            last = msg.content or last
            messages.append(msg.model_dump(exclude_none=True))
            if not msg.tool_calls:
                return msg.content or ""
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                result = await tool_executor(tc.function.name, args)
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(result, default=str),
                })
        return last
