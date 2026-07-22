"""Human-in-the-loop approval gate.

Known reads (fetch_/score_/query_/get_/list_/read_) run automatically. Writes
(create_/update_/delete_/mark_) require an explicit console y/N. Unknown tool
names fail closed: extending a server with a new verb can never silently bypass
the approval policy. Prefixes are configured in config.py.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass


@dataclass
class Decision:
    allowed: bool
    reason: str


def _short(args: dict, limit: int = 120) -> str:
    s = ", ".join(f"{k}={v!r}" for k, v in args.items())
    return s if len(s) <= limit else s[:limit] + "…"


class ApprovalGate:
    def __init__(
        self,
        write_prefixes: tuple[str, ...],
        read_prefixes: tuple[str, ...],
        auto_approve: bool = False,
        prompt_fn=input,
        out=print,
    ):
        self.write_prefixes = tuple(write_prefixes)
        self.read_prefixes = tuple(read_prefixes)
        self.auto_approve = auto_approve
        self._prompt = prompt_fn
        self._out = out

    def is_write(self, raw_name: str) -> bool:
        return raw_name.startswith(self.write_prefixes)

    def is_read(self, raw_name: str) -> bool:
        return raw_name.startswith(self.read_prefixes)

    def check(self, raw_name: str, namespaced: str, args: dict, summary: str | None = None) -> Decision:
        """Gate a pending call. `raw_name` is the un-namespaced tool name."""
        if self.is_read(raw_name):
            return Decision(True, "auto-allowed read")
        if not self.is_write(raw_name):
            return Decision(False, "denied: tool name is not covered by read/write policy")
        if self.auto_approve:
            return Decision(True, "auto-approved (AUTO_APPROVE)")

        self._out("\n" + "=" * 60)
        self._out("HUMAN APPROVAL REQUIRED — pending WRITE")
        self._out("=" * 60)
        self._out(summary or f"tool : {namespaced}\nargs : {_short(args)}")
        try:
            ans = self._prompt("Approve this write? [y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            ans = ""
        allowed = ans in ("y", "yes")
        return Decision(allowed, "human approved" if allowed else "human declined")

    # -- bulk operations: ONE approval for a whole batch of writes --------------
    # A per-write y/N would make bulk workflows (refresh-all, screening) unusable,
    # so the human decides once on a summary of the WHOLE batch, then the writes
    # inside run without further prompts. Still human-in-the-loop — just at the
    # granularity of the operation the human actually chose.
    def approve_batch(self, summary: str) -> Decision:
        """Ask once for a whole batch. Same UX as a single write approval."""
        if self.auto_approve:
            return Decision(True, "auto-approved (AUTO_APPROVE)")
        self._out("\n" + "=" * 60)
        self._out("HUMAN APPROVAL REQUIRED — pending BULK operation")
        self._out("=" * 60)
        self._out(summary)
        try:
            ans = self._prompt("Approve this batch? [y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            ans = ""
        allowed = ans in ("y", "yes")
        return Decision(allowed, "human approved batch" if allowed else "human declined batch")

    @contextmanager
    def batch(self):
        """Suppress per-write prompts inside an ALREADY-approved batch. Only use
        after approve_batch() returned allowed=True."""
        prev = self.auto_approve
        self.auto_approve = True
        try:
            yield
        finally:
            self.auto_approve = prev
