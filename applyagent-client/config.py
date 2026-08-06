"""Central config: loads .env + the server registry, and holds the approval /
logging rules. Nothing in the client hardcodes a URL, path, or model name — it
all resolves through here (spec: "config-driven").
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

# Everything resolves relative to this directory (the client root), so the app
# runs the same no matter what CWD you launch `python -m app.cli` from.
CLIENT_ROOT = Path(__file__).resolve().parent

# --- Approval policy (EDIT ME) -------------------------------------------------
# Writes require a human y/N; reads run automatically. Matched against the *raw*
# (un-namespaced) tool name, so it works across any server.
WRITE_PREFIXES: tuple[str, ...] = ("create_", "update_", "delete_", "mark_")
READ_PREFIXES: tuple[str, ...] = (
    "fetch_", "score_", "query_", "assess_", "get_", "list_", "read_",
)


@dataclass
class Config:
    root: Path
    llm_base_url: str
    llm_api_key: str
    llm_model: str                       # primary — kept for display and logging
    fit_threshold: float
    # Ordered model preference chain, primary first. The client abandons a model
    # once its daily quota is gone and continues with the next.
    llm_models: tuple[str, ...] = ()
    registry: dict = field(default_factory=dict)
    write_prefixes: tuple[str, ...] = WRITE_PREFIXES
    read_prefixes: tuple[str, ...] = READ_PREFIXES
    auto_approve: bool = False
    log_file: Path = CLIENT_ROOT / "applyagent.log"
    # How many jobs a bulk workflow (refresh-all, screening) runs at once. Kept
    # low by default: each refresh costs LLM calls and free tiers rate-limit.
    bulk_concurrency: int = 2
    # Bounded generator↔reviewer self-improvement. Two passes means at most one
    # automatic repair, preventing an open-ended and expensive agent loop.
    max_review_passes: int = 2
    review_quality_threshold: float = 85.0
    review_confidence_threshold: float = 0.70
    # --- rendered document style -------------------------------------------
    # Sources disagreed on name size and whether a street address belongs on a
    # résumé, so the disagreement is a preset rather than a hard-coded answer.
    # `modern` omits the street address; `yu_careerlink` matches the stricter
    # university submission standard (20pt name, address required).
    resume_preset: str = "modern"
    resume_font: str | None = None
    resume_body_pt: float | None = None
    resume_name_pt: float | None = None
    resume_margin_in: float | None = None
    resume_max_pages: int | None = None
    include_street_address: bool | None = None
    # Whether a draft must hit its ATS keyword target before it can be approved.
    ats_enforce: bool = True


def _load_registry(root: Path) -> dict:
    path = root / "mcp_servers.json"
    if not path.exists():
        raise FileNotFoundError(f"registry not found: {path}")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    servers = data.get("servers", data)  # accept either {"servers": {...}} or a bare map
    if not isinstance(servers, dict) or not servers:
        raise ValueError(f"{path} has no servers")
    return servers


def load_config() -> Config:
    load_dotenv(CLIENT_ROOT / ".env")

    base_url = os.environ.get("LLM_BASE_URL", "").strip()
    # LLM_MODEL accepts an ordered, comma-separated preference chain. Free tiers
    # meter some models as low as 20 requests per day, so the client abandons a
    # model once its daily quota is gone and continues on the next one. A single
    # value still works and simply means "no fallback".
    models = tuple(m.strip() for m in os.environ.get("LLM_MODEL", "").split(",")
                   if m.strip())
    model = models[0] if models else ""
    if not base_url or not model:
        raise RuntimeError(
            "LLM_BASE_URL and LLM_MODEL must be set. Run `cp .env.example .env` "
            "and fill them in (see .env.example)."
        )
    host = (urlsplit(base_url).hostname or "").lower()
    local_llm = host in {"localhost", "127.0.0.1", "::1"}
    remote_ack = os.environ.get("REMOTE_LLM_PII_ACK", "0").strip().lower() in (
        "1", "true", "yes")
    if not local_llm and not remote_ack:
        raise RuntimeError(
            "LLM_BASE_URL is remote. Drafting sends candidate profile evidence and "
            "job text, skill coaching evidence, and email sync sends matched email "
            "content, to that provider. "
            "Set REMOTE_LLM_PII_ACK=1 only after the user "
            "has explicitly accepted that disclosure, or use a local LLM endpoint."
        )

    try:
        threshold = float(os.environ.get("FIT_THRESHOLD", "0.7"))
    except ValueError as e:
        raise RuntimeError(f"FIT_THRESHOLD must be a number: {e}") from e

    try:
        bulk_concurrency = max(1, int(os.environ.get("BULK_CONCURRENCY", "2")))
    except ValueError as e:
        raise RuntimeError(f"BULK_CONCURRENCY must be an integer: {e}") from e

    try:
        max_review_passes = int(os.environ.get("MAX_REVIEW_PASSES", "2"))
        review_quality_threshold = float(os.environ.get("REVIEW_QUALITY_THRESHOLD", "85"))
        review_confidence_threshold = float(
            os.environ.get("REVIEW_CONFIDENCE_THRESHOLD", "0.70"))
    except ValueError as e:
        raise RuntimeError(f"review-loop settings must be numeric: {e}") from e
    if not 1 <= max_review_passes <= 3:
        raise RuntimeError("MAX_REVIEW_PASSES must be between 1 and 3")
    if not 0 <= review_quality_threshold <= 100:
        raise RuntimeError("REVIEW_QUALITY_THRESHOLD must be between 0 and 100")
    if not 0 <= review_confidence_threshold <= 1:
        raise RuntimeError("REVIEW_CONFIDENCE_THRESHOLD must be between 0 and 1")

    log_file = Path(os.environ.get("LOG_FILE", "applyagent.log"))
    if not log_file.is_absolute():
        log_file = CLIENT_ROOT / log_file

    def _optional(name: str, cast):
        """Style overrides are absent by default so the preset's value wins."""
        raw = os.environ.get(name, "").strip()
        if not raw:
            return None
        try:
            return cast(raw)
        except ValueError as e:
            raise RuntimeError(f"{name} is not a valid {cast.__name__}: {e}") from e

    def _flag(name: str):
        raw = os.environ.get(name, "").strip().lower()
        return None if not raw else raw in ("1", "true", "yes")

    resume_preset = os.environ.get("RESUME_PRESET", "modern").strip().lower() or "modern"
    resume_max_pages = _optional("RESUME_MAX_PAGES", int)
    if resume_max_pages is not None and not 1 <= resume_max_pages <= 3:
        raise RuntimeError("RESUME_MAX_PAGES must be between 1 and 3")

    return Config(
        root=CLIENT_ROOT,
        llm_base_url=base_url,
        llm_api_key=os.environ.get("LLM_API_KEY", "").strip() or "not-needed",
        llm_model=model,
        llm_models=models,
        fit_threshold=threshold,
        registry=_load_registry(CLIENT_ROOT),
        auto_approve=os.environ.get("AUTO_APPROVE", "0").strip().lower() in ("1", "true", "yes"),
        log_file=log_file,
        bulk_concurrency=bulk_concurrency,
        max_review_passes=max_review_passes,
        review_quality_threshold=review_quality_threshold,
        review_confidence_threshold=review_confidence_threshold,
        resume_preset=resume_preset,
        resume_font=os.environ.get("RESUME_FONT", "").strip() or None,
        resume_body_pt=_optional("RESUME_BODY_PT", float),
        resume_name_pt=_optional("RESUME_NAME_PT", float),
        resume_margin_in=_optional("RESUME_MARGIN_IN", float),
        resume_max_pages=resume_max_pages,
        include_street_address=_flag("INCLUDE_STREET_ADDRESS"),
        ats_enforce=os.environ.get("ATS_ENFORCE", "1").strip().lower()
        in ("1", "true", "yes"),
    )
