"""OpenAI-compatible LLM wrapper: a single-shot generate() plus the tool-calling
loop that is the heart of the self-made client engine:

    chat(tool_choice="auto") → on tool_call: callTool() → append result as a
    tool message → loop until the model answers.

The OpenAI SDK is synchronous, so calls run in a thread to stay await-friendly.
"""
from __future__ import annotations

import asyncio
import json
import random
import re

from openai import NotFoundError, OpenAI, RateLimitError

# Free and low tiers meter requests per minute, and one drafting run spends
# several calls in quick succession — so a 429 mid-pipeline is routine, not
# exceptional. Without this a rate limit destroys a run that was almost done.
_RATE_LIMIT_ATTEMPTS = 4
_RATE_LIMIT_FALLBACK = 20.0   # seconds, when the provider suggests nothing
_RETRY_AFTER = re.compile(r"retry(?:\s|_|-)?(?:in|after|delay)?\D{0,4}([\d.]+)\s*s", re.I)

# A per-DAY quota will not clear by waiting, so it means "use a different model",
# whereas a per-minute limit means "wait a moment". Telling them apart is what
# keeps the client from sleeping through a quota that resets tomorrow.
_DAILY_QUOTA = re.compile(r"per\s*day|PerDay|daily", re.I)


def _suggested_delay(error: Exception) -> float:
    """Honour the provider's own retry hint when it gives one."""
    match = _RETRY_AFTER.search(str(error))
    if match:
        try:
            return min(60.0, float(match.group(1)))
        except ValueError:
            pass
    return _RATE_LIMIT_FALLBACK


def _is_daily_quota(error: Exception) -> bool:
    return bool(_DAILY_QUOTA.search(str(error)))


class LLMClient:
    """OpenAI-compatible client with an ordered model preference list.

    `models` is tried in order. A model is abandoned for the rest of the session
    once its daily quota is gone — free tiers meter some models as low as 20
    requests per day, which one drafting run can exhaust on its own — and the
    next model in the list takes over. Per-minute limits are waited out instead,
    since those do clear.
    """

    def __init__(self, base_url: str, api_key: str, model, timeout: float = 300.0,
                 logger=None):
        models = [model] if isinstance(model, str) else list(model)
        self.models = [m.strip() for m in models if str(m).strip()]
        if not self.models:
            raise ValueError("at least one model must be configured")
        self._index = 0
        self._exhausted: set[str] = set()
        self.logger = logger
        # A timeout + retries so a stalled local endpoint surfaces as an actionable
        # error instead of hanging the pipeline forever.
        self.client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout, max_retries=1)

    @property
    def model(self) -> str:
        """The model currently in use."""
        return self.models[self._index]

    def _note(self, message: str) -> None:
        if self.logger is not None:
            self.logger.event(message)

    def _fall_back(self, reason: str) -> bool:
        """Move to the next usable model. False when none are left."""
        self._exhausted.add(self.model)
        for i in range(self._index + 1, len(self.models)):
            if self.models[i] not in self._exhausted:
                previous, self._index = self.model, i
                self._note(f"LLM fallback: {previous} → {self.model} ({reason})")
                return True
        return False

    def preflight(self) -> None:
        """Cheap live check that base_url + api_key + a usable model all work.

        Walks the preference list so a first choice that is missing or already
        out of daily quota falls through to the next rather than taking down
        startup — the whole point of configuring a fallback chain.
        """
        errors: list[str] = []
        while True:
            try:
                self.client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "user", "content": "ping"}],
                    max_tokens=1,
                )
                return
            except (RateLimitError, NotFoundError) as error:
                reason = ("daily quota exhausted" if _is_daily_quota(error)
                          else type(error).__name__)
                errors.append(f"{self.model}: {reason}")
                if not self._fall_back(reason):
                    raise RuntimeError(
                        "no configured model is usable — " + "; ".join(errors)
                    ) from error

    async def _create(self, **kwargs):
        """One chat completion, waiting out per-minute rate limits.

        The wait follows the provider's suggested delay where one is offered,
        with a little jitter so concurrent bulk workflows do not all wake at the
        same instant and immediately re-trip the limit.
        """
        last: Exception | None = None
        attempt = 0
        while True:
            kwargs["model"] = self.model
            try:
                return await asyncio.to_thread(
                    self.client.chat.completions.create, **kwargs)
            except RateLimitError as error:
                last = error
                # A daily quota does not clear by waiting — switch models now
                # rather than sleeping through a reset that is hours away.
                if _is_daily_quota(error):
                    if self._fall_back("daily quota exhausted"):
                        attempt = 0
                        continue
                    raise
                attempt += 1
                if attempt >= _RATE_LIMIT_ATTEMPTS:
                    if self._fall_back("rate limited repeatedly"):
                        attempt = 0
                        continue
                    raise
                await asyncio.sleep(_suggested_delay(error) + random.uniform(0.5, 2.5))
            except NotFoundError as error:
                # A model the endpoint does not serve is a config problem, but a
                # fallback list exists precisely so one bad name is survivable.
                last = error
                if self._fall_back("model not available"):
                    attempt = 0
                    continue
                raise
        raise last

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

        if last:
            return last
        # The turn budget ran out while the model was still calling tools, so it
        # never produced an answer. Ask once more with the tools withheld: the
        # caller needs a response, and returning "" here would silently fail
        # closed downstream as if the model had judged the work worthless.
        resp = await self._create(model=self.model, messages=messages)
        return resp.choices[0].message.content or ""
