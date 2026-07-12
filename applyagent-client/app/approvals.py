"""Human-in-the-loop approval gate.

Reads (fetch_/score_/query_/get_/list_) run automatically. Writes
(create_/update_/delete_) require an explicit console y/N — the client NEVER
auto-applies. Policy prefixes are configured in config.py.
"""
from __future__ import annotations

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

    def check(self, raw_name: str, namespaced: str, args: dict, summary: str | None = None) -> Decision:
        """Gate a pending call. `raw_name` is the un-namespaced tool name."""
        if not self.is_write(raw_name):
            return Decision(True, "auto-allowed read")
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
