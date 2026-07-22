"""Profile store + knowledge base for the Profile server.

The profile is ONE structured JSON document (data/profile.json) edited through
the `update_profile` tool — no hand-written markdown. On every save the profile
is re-chunked and re-embedded into a local Chroma collection so `query_profile`
and `score_job_fit` immediately see the new data (same process, no restart).

Embeddings are computed locally via Ollama (nomic-embed-text) — no profile text
or PII ever leaves the machine. Ollama must be running with the model pulled
(`ollama pull nomic-embed-text`).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re

import chromadb
import httpx
from chromadb import EmbeddingFunction, Embeddings

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
PROFILE_PATH = os.path.join(DATA_DIR, "profile.json")
VERSION_PATH = os.path.join(DATA_DIR, "profile_version.json")
CHROMA_DIR = os.path.join(DATA_DIR, "chroma")
COLLECTION_NAME = "profile"
OLLAMA_EMBED_URL = os.environ.get("OLLAMA_EMBED_URL", "http://localhost:11434/api/embed")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "nomic-embed-text")
_EMBED_BATCH = 64

# Sections and their entry shapes. `personal` is a dict; the rest are lists.
LIST_STR_SECTIONS = ("skills",)
ENTRY_SECTIONS = ("experience", "education", "projects")


class _OllamaEmbedder(EmbeddingFunction):
    """Local Ollama embed endpoint — no cloud API, PII stays on the machine."""

    def __init__(self):
        pass  # chroma requires an explicit __init__ on embedding functions

    def __call__(self, input: list[str]) -> Embeddings:
        out: list = []
        for i in range(0, len(input), _EMBED_BATCH):
            resp = httpx.post(
                OLLAMA_EMBED_URL,
                json={"model": EMBED_MODEL, "input": input[i : i + _EMBED_BATCH]},
                timeout=60,
            )
            resp.raise_for_status()
            out.extend(resp.json()["embeddings"])
        return out


_embedding_fn = _OllamaEmbedder()
_client: chromadb.api.ClientAPI | None = None


def _chroma() -> chromadb.api.ClientAPI:
    global _client
    if _client is None:
        _client = chromadb.PersistentClient(path=CHROMA_DIR)
    return _client


def get_collection():
    """Get-or-create the profile collection (cosine: similarity = 1 - distance)."""
    return _chroma().get_or_create_collection(
        name=COLLECTION_NAME,
        embedding_function=_embedding_fn,
        metadata={"hnsw:space": "cosine"},
    )


# ---------------------------------------------------------------------------
# profile document: load / save / validate
# ---------------------------------------------------------------------------
def empty_profile() -> dict:
    return {
        "personal": {
            "name": "", "email": "", "phone": "", "location": "",
            "linkedin": "", "github": "", "website": "", "summary": "",
            "years_experience": None, "interests": [],
        },
        "skills": [],
        "experience": [],   # {title, company, location, start, end, bullets: []}
        "education": [],    # {institution, degree, field, start, end, grade, details: []}
        "projects": [],     # {name, dates, tech: [], links: [], bullets: []}
    }


def load_profile() -> dict:
    try:
        with open(PROFILE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return empty_profile()
    except json.JSONDecodeError as e:
        raise RuntimeError(f"profile document is corrupt; refusing to overwrite {PROFILE_PATH}") from e


def save_profile(profile: dict) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = PROFILE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2, ensure_ascii=False)
    os.replace(tmp, PROFILE_PATH)


# ---------------------------------------------------------------------------
# profile version — a monotonic counter bumped on every successful save, kept
# in a sidecar file so profile.json's shape stays unchanged. Drafts record the
# version they were built from; the client compares to detect stale drafts.
# ---------------------------------------------------------------------------
def get_version() -> int:
    try:
        with open(VERSION_PATH, encoding="utf-8") as f:
            return int(json.load(f)["version"])
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return 1  # the seeded/initial profile counts as version 1


def bump_version() -> int:
    version = get_version() + 1
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = VERSION_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"version": version,
                   "updated_at": dt.datetime.now(dt.timezone.utc).isoformat()}, f)
    os.replace(tmp, VERSION_PATH)
    return version


def _str_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(v).strip() for v in value if str(v).strip()]


def normalize_profile(raw: dict) -> tuple[dict, list[str]]:
    """Coerce an incoming profile into the canonical shape; return (profile, errors).

    Name + email are REQUIRED — they anchor the résumé header and make the
    profile a real 'account'. Everything else is optional but shape-checked.
    """
    errors: list[str] = []
    if not isinstance(raw, dict):
        return empty_profile(), ["profile must be a JSON object"]

    prof = empty_profile()
    personal_in = raw.get("personal") or {}
    if not isinstance(personal_in, dict):
        errors.append("personal must be an object")
        personal_in = {}
    p = prof["personal"]
    for key in ("name", "email", "phone", "location", "linkedin", "github",
                "website", "summary"):
        p[key] = str(personal_in.get(key) or "").strip()
    p["interests"] = _str_list(personal_in.get("interests"))
    years = personal_in.get("years_experience")
    if years in (None, ""):
        p["years_experience"] = None
    else:
        try:
            p["years_experience"] = float(years)
        except (TypeError, ValueError):
            errors.append("personal.years_experience must be a number")

    if not p["name"]:
        errors.append("personal.name is required")
    if not p["email"]:
        errors.append("personal.email is required")
    elif not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", p["email"]):
        errors.append("personal.email does not look like an email address")

    prof["skills"] = _str_list(raw.get("skills"))

    entry_fields = {
        "experience": ("title", "company", "location", "start", "end"),
        "education": ("institution", "degree", "field", "start", "end", "grade"),
        "projects": ("name", "dates"),
    }
    entry_required = {
        "experience": ("title", "company"),
        "education": ("institution", "degree"),
        "projects": ("name",),
    }
    bullets_key = {"experience": "bullets", "education": "details", "projects": "bullets"}

    for section in ENTRY_SECTIONS:
        items = raw.get(section) or []
        if not isinstance(items, list):
            errors.append(f"{section} must be a list")
            continue
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                errors.append(f"{section}[{i}] must be an object")
                continue
            entry = {f: str(item.get(f) or "").strip() for f in entry_fields[section]}
            entry[bullets_key[section]] = _str_list(item.get(bullets_key[section]))
            if section == "projects":
                entry["tech"] = _str_list(item.get("tech"))
                entry["links"] = _str_list(item.get("links"))
            missing = [f for f in entry_required[section] if not entry[f]]
            if missing:
                errors.append(f"{section}[{i}] is missing required field(s): {', '.join(missing)}")
            prof[section].append(entry)

    return prof, errors


# ---------------------------------------------------------------------------
# derived ATS meta (what score_job_fit parses as fields, not text)
# ---------------------------------------------------------------------------
_DEGREE_RANKS = (
    (5, re.compile(r"\b(phd|doctor)", re.IGNORECASE)),
    (4, re.compile(r"\b(master|mba|m\.?sc?\b)", re.IGNORECASE)),
    (3, re.compile(r"\b(bachelor|b\.?sc?\b|b\.?s\b|b\.?a\b)", re.IGNORECASE)),
    (2, re.compile(r"\bassociate", re.IGNORECASE)),
    (1, re.compile(r"\bhigh school", re.IGNORECASE)),
)
_DEGREE_NAMES = {1: "high school", 2: "associate", 3: "bachelor", 4: "master", 5: "phd"}
_YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")
_PRESENT_RE = re.compile(r"\b(present|current|now|ongoing)\b", re.IGNORECASE)


def _years_span(experience: list[dict]) -> float | None:
    """Total years covered by employment intervals, without double-counting.

    The old earliest-start/latest-end span counted career gaps as experience
    (2000–2002 plus 2020–2022 became 22 years). Year precision is sufficient for
    the current profile schema; overlapping roles are merged.
    """
    intervals: list[tuple[int, int]] = []
    this_year = dt.date.today().year
    for e in experience:
        sm = _YEAR_RE.search(str(e.get("start", "")))
        end_txt = str(e.get("end", ""))
        em = _YEAR_RE.search(end_txt)
        if not sm:
            continue
        start = int(sm.group(0))
        end = this_year if (_PRESENT_RE.search(end_txt) or not end_txt.strip()) \
            else int(em.group(0)) if em else start
        intervals.append((start, max(start, end)))
    if not intervals:
        return None
    total = 0
    cur_start, cur_end = sorted(intervals)[0]
    for start, end in sorted(intervals)[1:]:
        if start <= cur_end:
            cur_end = max(cur_end, end)
        else:
            total += cur_end - cur_start
            cur_start, cur_end = start, end
    total += cur_end - cur_start
    return float(max(0, total))


def derive_meta(profile: dict) -> dict:
    """highest_degree / total_years_experience / seniority_level, derived from
    the structured profile (the user may pin years_experience explicitly)."""
    degree_rank = 0
    for edu in profile.get("education", []):
        text = f"{edu.get('degree', '')} {edu.get('field', '')}"
        for rank, rx in _DEGREE_RANKS:
            if rx.search(text):
                degree_rank = max(degree_rank, rank)
                break
    years = profile.get("personal", {}).get("years_experience")
    if years is None:
        years = _years_span(profile.get("experience", []))
    if years is None:
        seniority = ""
    elif years < 3:
        seniority = "entry"
    elif years < 6:
        seniority = "mid"
    elif years < 9:
        seniority = "senior"
    else:
        seniority = "lead"
    return {
        "highest_degree": _DEGREE_NAMES.get(degree_rank, ""),
        "total_years_experience": years,
        "seniority_level": seniority,
    }


# ---------------------------------------------------------------------------
# chunking + rebuild
# ---------------------------------------------------------------------------
def _identity_chunk(p: dict) -> str:
    parts = [f"Full name: {p['name']}", f"Email: {p['email']}"]
    for key, label in (("phone", "Phone"), ("location", "Location"),
                       ("linkedin", "LinkedIn"), ("github", "GitHub"),
                       ("website", "Website")):
        if p.get(key):
            parts.append(f"{label}: {p[key]}")
    return ". ".join(parts)


def chunk_profile(profile: dict) -> tuple[list[str], list[str], list[dict]]:
    """Flatten the structured profile into retrieval chunks. Every chunk carries
    enough context (company/project name) to stand alone as evidence."""
    ids, docs, metas = [], [], []

    def add(section: str, text: str):
        text = text.strip()
        if len(text) >= 8:
            ids.append(f"{section}::{len(ids)}")
            docs.append(text)
            metas.append({"source": section, "type": section})

    p = profile.get("personal", {})
    add("personal", _identity_chunk(p))
    if p.get("summary"):
        add("personal", f"Professional summary: {p['summary']}")
    for interest in p.get("interests", []):
        add("interests", f"Interest / hobby: {interest}")

    for skill in profile.get("skills", []):
        add("skills", skill)

    for e in profile.get("experience", []):
        where = f"{e.get('title')} at {e.get('company')}"
        dates = " – ".join(x for x in (e.get("start"), e.get("end")) if x)
        head = where + (f" ({dates}" + (f", {e['location']})" if e.get("location") else ")") if dates else "")
        add("experience", head)
        for b in e.get("bullets", []):
            add("experience", f"{e.get('company')} — {e.get('title')}: {b}")

    for e in profile.get("education", []):
        dates = " – ".join(x for x in (e.get("start"), e.get("end")) if x)
        head = f"{e.get('degree')} in {e.get('field')}" if e.get("field") else e.get("degree", "")
        head = f"{head}, {e.get('institution')}" + (f" ({dates})" if dates else "")
        if e.get("grade"):
            head += f" — {e['grade']}"
        add("education", head)
        for d in e.get("details", []):
            add("education", f"{e.get('institution')}: {d}")

    for pr in profile.get("projects", []):
        head = f"Project: {pr.get('name')}"
        if pr.get("dates"):
            head += f" ({pr['dates']})"
        if pr.get("tech"):
            head += " — tech: " + ", ".join(pr["tech"])
        add("projects", head)
        for b in pr.get("bullets", []):
            add("projects", f"{pr.get('name')}: {b}")

    return ids, docs, metas


def rebuild(profile: dict) -> int:
    """Re-embed the whole profile and swap the collection. Embeddings are computed
    BEFORE the old collection is dropped, so an Ollama failure leaves the previous
    KB intact instead of half-destroyed."""
    ids, docs, metas = chunk_profile(profile)
    if not docs:
        raise ValueError("profile contains no indexable text")
    embeddings = _embedding_fn(docs)  # may raise — old collection still whole

    client = _chroma()
    try:
        client.delete_collection(COLLECTION_NAME)
    except Exception:  # noqa: BLE001 — may not exist yet
        pass
    collection = get_collection()
    collection.add(ids=ids, documents=docs, metadatas=metas, embeddings=embeddings)
    return len(ids)


if __name__ == "__main__":
    n = rebuild(load_profile())
    print(f"Indexed {n} profile chunks into '{COLLECTION_NAME}' at {CHROMA_DIR}")
