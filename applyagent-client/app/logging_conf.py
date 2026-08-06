"""Structured audit logging → file AND console.

Every tool call and result is recorded, but PII (profile evidence, drafted
documents, raw job text) is redacted and long strings truncated, so the audit
trail never leaks candidate data or secrets. Scores survive redaction so the
gate decision is auditable.
"""
from __future__ import annotations

import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

# Keys whose *values* are candidate PII / untrusted bulk text → never logged raw.
PII_KEYS = {
    "text", "evidence", "matches", "job_text", "documents", "docs",
    "resume", "cover_letter", "draft", "review_notes",
    # structured profile payloads (get_profile / update_profile)
    "profile", "meta", "personal", "experience", "education", "projects",
    "skills", "interests",
    # inbox data is personal correspondence and must never land in the audit log
    "body", "subject", "from_email", "from_name", "from_domain", "to_email",
    "auth", "note", "edit_notes", "override_reason",
    # Career Intelligence requirements, profile excerpts, and generated coaching.
    "requirements", "skill_requirements", "skill_analysis", "observations",
    "raw_requirement", "evidence_excerpt", "assessment_reason",
    "contributing_applications", "interview_prep", "content",
}
_MAX_STR = 160


def _redact(obj):
    """Recursively mask PII keys and truncate long strings."""
    if isinstance(obj, dict):
        return {k: ("<redacted>" if k in PII_KEYS else _redact(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        out = [_redact(x) for x in obj[:5]]
        if len(obj) > 5:
            out.append(f"<+{len(obj) - 5} more>")
        return out
    if isinstance(obj, str) and len(obj) > _MAX_STR:
        return obj[:_MAX_STR] + f"...<+{len(obj) - _MAX_STR} chars>"
    return obj


def _dumps(obj) -> str:
    return json.dumps(_redact(obj), default=str, ensure_ascii=False)


class AuditLogger:
    def __init__(self, log_file: Path, level: int = logging.INFO):
        self._log = logging.getLogger("applyagent")
        self._log.setLevel(level)
        self._log.propagate = False
        if not self._log.handlers:
            fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
            fh = RotatingFileHandler(
                log_file, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
            fh.setFormatter(fmt)
            ch = logging.StreamHandler()
            ch.setFormatter(logging.Formatter("  [audit] %(message)s"))
            self._log.addHandler(fh)
            self._log.addHandler(ch)

    def log_call(self, agent: str, tool: str, args: dict, approved: bool, reason: str):
        self._log.info(
            "TOOL_CALL agent=%s tool=%s approved=%s reason=%s args=%s",
            agent, tool, approved, reason, _dumps(args),
        )

    def log_result(self, agent: str, tool: str, data):
        # Surface the score explicitly so the fit gate is auditable at a glance.
        score = data.get("overall_score") if isinstance(data, dict) else None
        self._log.info(
            "TOOL_RESULT agent=%s tool=%s score=%s result=%s",
            agent, tool, score, _dumps(data),
        )

    def event(self, msg: str):
        self._log.info("EVENT %s", msg)

    def info(self, msg: str):
        self._log.info(msg)

    def warning(self, msg: str):
        self._log.warning(msg)

    def error(self, msg: str):
        self._log.error(msg)
