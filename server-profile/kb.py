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
import uuid

import chromadb
import httpx
from chromadb import EmbeddingFunction, Embeddings
from chromadb.errors import NotFoundError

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
ENTRY_SECTIONS = ("experience", "education", "projects", "activities")

# Flat sections: lists of small records with no bullets. They exist so the
# résumé's HONORS, CERTIFICATIONS, LANGUAGES, MEMBERSHIPS, PUBLICATIONS and
# CONFERENCES sections have somewhere to come from — previously they could not
# be generated at all, because the profile had no field to hold them.
RECORD_SECTIONS = {
    "awards": ("name", "organization", "date"),
    "certifications": ("name", "organization", "date"),
    "languages": ("language", "proficiency"),
    "memberships": ("name", "start", "end"),
}
# Pre-formatted citation/plain strings.
TEXT_SECTIONS = ("publications", "conferences", "coursework")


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


def embed_texts(texts: list[str]) -> Embeddings:
    """Embed arbitrary local text with the profile server's configured model."""
    return _embedding_fn(texts)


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
            "name": "", "email": "", "phone": "", "location": "", "address": "",
            "linkedin": "", "github": "", "website": "", "summary": "",
            "years_experience": None, "interests": [],
        },
        "skills": [],
        "experience": [],   # {title, company, location, start, end, category, descriptor, bullets: []}
        "education": [],    # {institution, school, degree, field, start, end, grade, study_abroad, details: []}
        "projects": [],     # {name, dates, tech: [], links: [], bullets: []}
        "activities": [],   # {title, organization, location, start, end, bullets: []}
        "awards": [],           # {name, organization, date}
        "certifications": [],   # {name, organization, date}
        "languages": [],        # {language, proficiency}
        "memberships": [],      # {name, start, end}
        "publications": [],     # pre-formatted citation strings
        "conferences": [],      # pre-formatted citation strings
        "coursework": [],       # course names, selected per target role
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


def _file_snapshot(path: str) -> bytes | None:
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _write_json_temp(path: str, value: object, token: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{token}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=2, ensure_ascii=False)
    return tmp


def _restore_file(path: str, snapshot: bytes | None, token: str) -> None:
    if snapshot is None:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    tmp = f"{path}.{token}.rollback"
    with open(tmp, "wb") as f:
        f.write(snapshot)
    os.replace(tmp, path)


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
    for key in ("name", "email", "phone", "location", "address", "linkedin",
                "github", "website", "summary"):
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
        "experience": ("title", "company", "location", "start", "end",
                       "category", "descriptor"),
        "education": ("institution", "school", "degree", "field", "start", "end",
                      "grade", "study_abroad"),
        "projects": ("name", "dates"),
        "activities": ("title", "organization", "location", "start", "end"),
    }
    entry_required = {
        "experience": ("title", "company"),
        "education": ("institution", "degree"),
        "projects": ("name",),
        "activities": ("title", "organization"),
    }
    bullets_key = {"experience": "bullets", "education": "details",
                   "projects": "bullets", "activities": "bullets"}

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

    # Flat record sections — shape-checked, but nothing here is required. A
    # profile with no awards is normal, not an error.
    for section, fields in RECORD_SECTIONS.items():
        items = raw.get(section) or []
        if not isinstance(items, list):
            errors.append(f"{section} must be a list")
            continue
        for i, item in enumerate(items):
            if isinstance(item, str):
                # Accept a bare string for the section's leading field, so
                # "certifications": ["AWS Solutions Architect"] still works.
                item = {fields[0]: item}
            if not isinstance(item, dict):
                errors.append(f"{section}[{i}] must be an object or a string")
                continue
            record = {f: str(item.get(f) or "").strip() for f in fields}
            if not record[fields[0]]:
                errors.append(f"{section}[{i}] is missing required field: {fields[0]}")
                continue
            prof[section].append(record)

    for section in TEXT_SECTIONS:
        value = raw.get(section)
        if value is not None and not isinstance(value, (list, tuple, str)):
            errors.append(f"{section} must be a list of strings")
            continue
        prof[section] = _str_list(value)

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
        if e.get("descriptor"):
            add("experience", f"{e.get('company')} — {e['descriptor']}")
        for b in e.get("bullets", []):
            add("experience", f"{e.get('company')} — {e.get('title')}: {b}")

    for e in profile.get("education", []):
        dates = " – ".join(x for x in (e.get("start"), e.get("end")) if x)
        head = f"{e.get('degree')} in {e.get('field')}" if e.get("field") else e.get("degree", "")
        head = f"{head}, {e.get('institution')}" + (f" ({dates})" if dates else "")
        if e.get("grade"):
            head += f" — {e['grade']}"
        add("education", head)
        if e.get("study_abroad"):
            add("education", f"{e.get('institution')} study abroad: {e['study_abroad']}")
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

    for a in profile.get("activities", []):
        where = f"{a.get('title')} at {a.get('organization')}"
        dates = " – ".join(x for x in (a.get("start"), a.get("end")) if x)
        add("activities", where + (f" ({dates})" if dates else ""))
        for b in a.get("bullets", []):
            add("activities", f"{a.get('organization')} — {a.get('title')}: {b}")

    for aw in profile.get("awards", []):
        parts = [aw.get("name"), aw.get("organization"), aw.get("date")]
        add("awards", "Award: " + ", ".join(x for x in parts if x))

    for c in profile.get("certifications", []):
        parts = [c.get("name"), c.get("organization"), c.get("date")]
        add("certifications", "Certification: " + ", ".join(x for x in parts if x))

    for lang in profile.get("languages", []):
        proficiency = lang.get("proficiency")
        add("languages", f"Language: {lang.get('language')}"
                         + (f" ({proficiency})" if proficiency else ""))

    for m in profile.get("memberships", []):
        dates = " – ".join(x for x in (m.get("start"), m.get("end")) if x)
        add("memberships", f"Professional membership: {m.get('name')}"
                           + (f" ({dates})" if dates else ""))

    for pub in profile.get("publications", []):
        add("publications", f"Publication: {pub}")
    for conf in profile.get("conferences", []):
        add("conferences", f"Conference presentation: {conf}")
    for course in profile.get("coursework", []):
        add("coursework", f"Coursework: {course}")

    return ids, docs, metas


def _stage_collection(profile: dict, token: str):
    """Build a complete temporary collection without touching the active KB."""
    ids, docs, metas = chunk_profile(profile)
    if not docs:
        raise ValueError("profile contains no indexable text")
    embeddings = _embedding_fn(docs)

    client = _chroma()
    staging_name = f"{COLLECTION_NAME}-staging-{token}"
    staging = client.create_collection(
        name=staging_name,
        embedding_function=_embedding_fn,
        metadata={"hnsw:space": "cosine"},
    )
    try:
        staging.add(ids=ids, documents=docs, metadatas=metas, embeddings=embeddings)
    except Exception:
        try:
            client.delete_collection(staging_name)
        except Exception:  # noqa: BLE001 — preserve the original build failure
            pass
        raise
    return client, staging, staging_name, len(ids)


def _activate_staging(client, staging, staging_name: str, token: str) -> None:
    """Swap a complete staging collection into place, restoring the old KB on failure."""
    backup_name = f"{COLLECTION_NAME}-backup-{token}"
    try:
        active = client.get_collection(COLLECTION_NAME, embedding_function=_embedding_fn)
    except NotFoundError:
        active = None

    if active is not None:
        active.modify(name=backup_name)
    try:
        staging.modify(name=COLLECTION_NAME)
    except Exception:
        if active is not None:
            active.modify(name=COLLECTION_NAME)
        try:
            client.delete_collection(staging_name)
        except Exception:  # noqa: BLE001 — preserve the activation failure
            pass
        raise

    if active is not None:
        try:
            client.delete_collection(backup_name)
        except Exception:
            # The new active collection is complete; an orphaned backup is safer
            # than rolling back a successful commit because cleanup failed.
            pass


def _discard_staging(client, staging_name: str) -> None:
    try:
        client.delete_collection(staging_name)
    except Exception:  # noqa: BLE001 — cleanup must not hide the real failure
        pass


def replace_profile(profile: dict) -> tuple[int, int]:
    """Transactionally replace JSON + version + KB during normal operation.

    Embeddings and the full staging collection are prepared first. File commits
    are rolled back if either file write or the collection swap fails. The profile
    server serializes tool access around this operation, so readers never observe
    the intermediate state. This is failure-atomic, not a crash-recovery journal.
    """
    token = uuid.uuid4().hex
    client, staging, staging_name, chunks = _stage_collection(profile, token)
    old_profile = _file_snapshot(PROFILE_PATH)
    old_version = _file_snapshot(VERSION_PATH)
    version = get_version() + 1
    profile_tmp = version_tmp = None
    try:
        profile_tmp = _write_json_temp(PROFILE_PATH, profile, token)
        version_tmp = _write_json_temp(VERSION_PATH, {
            "version": version,
            "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }, token)
        os.replace(profile_tmp, PROFILE_PATH)
        profile_tmp = None
        os.replace(version_tmp, VERSION_PATH)
        version_tmp = None
        _activate_staging(client, staging, staging_name, token)
    except Exception as error:
        rollback_errors = []
        for path, snapshot in ((PROFILE_PATH, old_profile), (VERSION_PATH, old_version)):
            try:
                _restore_file(path, snapshot, token)
            except Exception as rollback_error:  # noqa: BLE001 — report an inconsistent store
                rollback_errors.append(f"{path}: {rollback_error}")
        _discard_staging(client, staging_name)
        if rollback_errors:
            raise RuntimeError(
                "profile update failed and rollback was incomplete: "
                + "; ".join(rollback_errors)
            ) from error
        raise
    finally:
        for tmp in (profile_tmp, version_tmp):
            if tmp:
                try:
                    os.remove(tmp)
                except FileNotFoundError:
                    pass
    return chunks, version


def rebuild(profile: dict) -> int:
    """Re-embed and safely swap the KB without changing profile JSON/version."""
    token = uuid.uuid4().hex
    client, staging, staging_name, chunks = _stage_collection(profile, token)
    try:
        _activate_staging(client, staging, staging_name, token)
    except Exception:
        _discard_staging(client, staging_name)
        raise
    return chunks


if __name__ == "__main__":
    n = rebuild(load_profile())
    print(f"Indexed {n} profile chunks into '{COLLECTION_NAME}' at {CHROMA_DIR}")
