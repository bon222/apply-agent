"""Deterministic, no-LLM browser fixture for the ApplyAgent single-file UI.

Run from the repository root:
    python scripts/browser_fixture_server.py

It serves the real index.html with bounded fake API data. No profile or tracker
files are read or written. This is intentionally small: it exists for repeatable
visual regression checks, not as a second application backend.
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "applyagent-client" / "web" / "static" / "index.html"
HOST, PORT = "127.0.0.1", 8877


def observation(skill, key, state, raw, excerpt, importance="required"):
    return {
        "canonical_skill": skill, "canonical_key": key, "raw_requirement": raw,
        "importance": importance, "category": "technical", "skill_type": "tool",
        "source_section": "required" if importance == "required" else "preferred",
        "frequency": 2 if importance == "required" else 1,
        "extraction_confidence": 0.92, "evidence_state": state,
        "evidence_score": {"strong": 0.81, "partial": 0.65,
                           "not_evidenced": 0.12, "unknown": 0.0}[state],
        "evidence_excerpt": excerpt,
        "assessment_reason": (
            "The stored profile names this skill directly." if state == "strong" else
            "Related profile evidence exists, but support is not direct enough." if state == "partial" else
            "No sufficiently relevant evidence was retrieved from the stored profile."
        ),
    }


ANALYSIS_CURRENT = {
    "schema_version": 2, "status": "ready", "analyzed_at": "2026-07-28T12:00:00+00:00",
    "extractor": "hybrid_llm_v2", "role_family": "Machine Learning Engineering",
    "evidence_profile_version": 5,
    "observations": [
        observation("Python", "python", "strong", "Production Python experience",
                    "Built and operated Python model-evaluation services."),
        observation("Kubernetes", "kubernetes", "partial",
                    "Experience deploying services with Kubernetes",
                    "Deployed containerized Python services using Docker."),
        observation("MLOps", "mlops", "not_evidenced",
                    "Own machine learning operations workflows", "", importance="preferred"),
    ],
    "summary": {"strong": 1, "partial": 1, "not_evidenced": 1, "unknown": 0},
}
ANALYSIS_STALE = {
    **ANALYSIS_CURRENT,
    "evidence_profile_version": 4,
    "observations": [
        observation("Kubernetes", "kubernetes", "partial",
                    '<img src=x onerror="alert(1)"> Kubernetes platform ownership',
                    "Deployed containerized Python services using Docker."),
        observation("Cross-functional collaboration", "cross-functional collaboration",
                    "strong", "Work across product and engineering",
                    "Led cross-functional delivery with product and engineering."),
    ],
    "summary": {"strong": 1, "partial": 1, "not_evidenced": 0, "unknown": 0},
}

ENTRIES = [
    {"entry_id": "app-0001", "job_url": "https://example.com/jobs/ml-platform",
     "company": "Northstar Labs", "position": "ML Platform Engineer",
     "status": "pending_review", "score": 0.86, "rating": "strong",
     "reason": "awaiting review", "has_documents": True, "review_pass": True,
     "review_quality_score": 91, "review_confidence": 0.88,
     "allowed_statuses": [], "needs_update": True, "profile_version": 4,
     "has_skill_analysis": True, "skill_analysis_status": "ready",
     "skill_analysis_profile_version": 5, "skill_analysis_summary": ANALYSIS_CURRENT["summary"],
     "role_family": "Machine Learning Engineering", "has_interview_prep": True,
     "created_at": "2026-07-25T10:00:00+00:00", "updated_at": "2026-07-28T12:00:00+00:00",
     "status_history": [{"from": None, "to": "pending_review",
                          "at": "2026-07-25T10:00:00+00:00", "source": "created"}]},
    {"entry_id": "app-0002", "job_url": "https://example.com/jobs/ml-infra",
     "company": "River AI", "position": "Machine Learning Infrastructure Engineer",
     "status": "flagged", "score": 0.61, "rating": "mixed",
     "reason": "below fit threshold; retained for skill patterns", "has_documents": False,
     "allowed_statuses": [], "needs_update": False,
     "has_skill_analysis": True, "skill_analysis_status": "ready",
     "skill_analysis_profile_version": 4, "skill_analysis_summary": ANALYSIS_STALE["summary"],
     "role_family": "Machine Learning Engineering", "has_interview_prep": False,
     "created_at": "2026-07-20T10:00:00+00:00", "updated_at": "2026-07-20T10:00:00+00:00",
     "status_history": [{"from": None, "to": "flagged",
                          "at": "2026-07-20T10:00:00+00:00", "source": "created"}]},
    {"entry_id": "app-0003", "job_url": "https://example.com/jobs/legacy",
     "company": "Legacy Co", "position": "Data Engineer", "status": "recorded",
     "score": None, "rating": "", "reason": "legacy record", "has_documents": False,
     "allowed_statuses": [], "needs_update": False, "has_skill_analysis": False,
     "skill_analysis_status": None, "skill_analysis_profile_version": None,
     "skill_analysis_summary": {}, "role_family": "", "has_interview_prep": False,
     "created_at": "2026-06-01T10:00:00+00:00", "updated_at": "2026-06-01T10:00:00+00:00",
     "status_history": [{"from": None, "to": "recorded",
                          "at": "2026-06-01T10:00:00+00:00", "source": "created"}]},
    {"entry_id": "app-0004", "job_url": "https://example.com/jobs/quality",
     "company": "Cedar Systems", "position": "Applied AI Engineer",
     "status": "pending_review", "score": 0.79, "rating": "strong",
     "reason": "automated review blocked; needs revision", "has_documents": True,
     "review_pass": False, "review_quality_score": 78, "review_confidence": 0.83,
     "allowed_statuses": [], "needs_update": False, "profile_version": 5,
     "has_skill_analysis": True, "skill_analysis_status": "ready",
     "skill_analysis_profile_version": 5, "skill_analysis_summary": ANALYSIS_CURRENT["summary"],
     "role_family": "Machine Learning Engineering", "has_interview_prep": False,
     "created_at": "2026-07-27T10:00:00+00:00", "updated_at": "2026-07-28T14:00:00+00:00",
     "status_history": [{"from": None, "to": "pending_review",
                          "at": "2026-07-27T10:00:00+00:00", "source": "created"}]},
    {"entry_id": "app-0005", "job_url": "https://example.com/jobs/product-data",
     "company": "Juniper Works", "position": "Product Data Scientist",
     "status": "submitted", "score": 0.82, "rating": "strong",
     "reason": "submitted by candidate", "has_documents": True, "review_pass": True,
     "review_quality_score": 90, "review_confidence": 0.9,
     "allowed_statuses": ["interviewing", "declined", "ghosted"],
     "needs_update": False, "profile_version": 5,
     "has_skill_analysis": True, "skill_analysis_status": "ready",
     "skill_analysis_profile_version": 5, "skill_analysis_summary": ANALYSIS_CURRENT["summary"],
     "role_family": "Data Science", "has_interview_prep": False,
     "created_at": "2026-07-22T10:00:00+00:00", "updated_at": "2026-07-29T09:00:00+00:00",
     "status_history": [{"from": "ready_to_submit", "to": "submitted",
                          "at": "2026-07-29T09:00:00+00:00", "source": "human"}]},
]


def pattern(skill, key, strong, partial, missing, applications):
    return {
        "canonical_skill": skill, "canonical_key": key, "category": "technical",
        "application_count": len(applications), "required_count": len(applications),
        "preferred_count": 0, "strong_count": strong, "partial_count": partial,
        "not_evidenced_count": missing, "unknown_count": 0,
        "last_seen": "2026-07-25T10:00:00+00:00",
        "contributing_applications": applications,
    }


CONTRIBUTORS = [
    {"entry_id": "app-0001", "company": "Northstar Labs", "position": "ML Platform Engineer",
     "status": "pending_review", "importance": "required", "evidence_state": "partial",
     "raw_requirement": "Experience deploying services with Kubernetes"},
    {"entry_id": "app-0002", "company": "River AI",
     "position": "Machine Learning Infrastructure Engineer", "status": "flagged",
     "importance": "required", "evidence_state": "partial",
     "raw_requirement": "Kubernetes platform ownership"},
]
KUBERNETES = pattern("Kubernetes", "kubernetes", 0, 2, 0, CONTRIBUTORS)
PYTHON = pattern("Python", "python", 1, 0, 0, [
    {**CONTRIBUTORS[0], "evidence_state": "strong", "raw_requirement": "Production Python"}])
FOCUS = {**KUBERNETES, "explanation": (
    "Kubernetes appeared in 2 tracked applications, including 2 required occurrences. "
    "Stored profile evidence was partial in 2 and not evidenced in 0.")}


def career(role=""):
    return {
        "role_family": role, "current_profile_version": 5, "applications_count": 3,
        "analyzed_count": 2, "pending_count": 1, "stale_count": 1,
        "unavailable_count": 0,
        "available_role_families": ["Machine Learning Engineering"],
        "top_strengths": [PYTHON], "recurring_gaps": [KUBERNETES],
        "recommended_focus": FOCUS, "all_skills": [KUBERNETES, PYTHON],
    }


def skill_intelligence(entry_id):
    stale = entry_id == "app-0002"
    application = next(entry for entry in ENTRIES if entry["entry_id"] == entry_id)
    analysis = (ANALYSIS_STALE if stale else ANALYSIS_CURRENT
                if application.get("has_skill_analysis") else None)
    prep = ({"generated_at": "2026-07-28T13:00:00+00:00", "evidence_profile_version": 5,
             "skill_analysis_schema_version": 2, "prompt_version": "career-intelligence-v2",
             "content": "# Interview focus\nEmphasize grounded Python delivery evidence.\n\n## Claims to avoid\nDo not claim direct Kubernetes ownership."}
            if entry_id == "app-0001" else None)
    return {
        "application": application,
        "skill_analysis": analysis, "stale": stale, "current_profile_version": 5,
        "cross_application_context": {
            "python": {"application_count": 1, "analyzed_count": 2},
            "kubernetes": {"application_count": 2, "analyzed_count": 2},
            "mlops": {"application_count": 1, "analyzed_count": 2},
            "cross-functional collaboration": {"application_count": 1, "analyzed_count": 2},
        },
        "interview_prep": prep, "interview_prep_valid": bool(prep),
        "interview_prep_stale": False,
        "interview_prep_html": (
            "<h1>Interview focus</h1><p>Emphasize grounded Python delivery evidence.</p>"
            "<h2>Claims to avoid</h2><p>Do not claim direct Kubernetes ownership.</p>"
            if prep else ""),
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def send_json(self, value, status=200):
        payload = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == "/":
            payload = INDEX.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        elif path == "/api/health":
            self.send_json({"ready": True, "error": ""})
        elif path == "/api/entries":
            self.send_json({"count": len(ENTRIES), "entries": ENTRIES})
        elif path == "/api/career-intelligence":
            self.send_json(career(parse_qs(parsed.query).get("role_family", [""])[0]))
        elif path.startswith("/api/runs/"):
            run_id = path.rsplit("/", 1)[-1]
            if run_id == "backfill":
                result = {"analyzed": 1, "already_analyzed": 2, "unavailable": 0,
                          "failed": 0, "count": 3}
            elif run_id == "email":
                result = {"applied": [], "suggestions": [], "unmatched": [], "other": [],
                          "counts": {"applied": 0, "suggestions": 0,
                                     "unmatched": 0, "other": 0}}
            elif run_id == "screen":
                result = {"count": 2, "shortlisted": 1, "flagged": 0, "existing": 0,
                          "failed": 1, "results": [
                              {"url": "https://example.com/jobs/new", "ok": True,
                               "status": "shortlisted", "position": "AI Engineer",
                               "company": "Example Co", "entry_id": "app-0006"},
                              {"url": "https://bad.example/jobs/missing", "ok": False,
                               "error": "posting could not be fetched"},
                          ]}
            elif run_id == "apply":
                result = {"status": "pending_review", "entry_id": "app-0001",
                          "review_pass": True}
            elif run_id == "refresh-all":
                result = {"count": 1, "refreshed": 1, "failed": 0}
            elif run_id in {"draft", "refresh", "revise"}:
                result = {"status": "pending_review", "entry_id": "app-0001",
                          "review_pass": True}
            else:
                result = {"status": "ready", "entry_id": "app-0002"}
            self.send_json({"status": "done", "stage": "done", "message": "Done",
                            "result": result, "error": None})
        elif path == "/api/profile":
            self.send_json({"profile": {"personal": {"name": "Alex Chen",
                "email": "alex@example.test", "interests": []}, "skills": ["Python"],
                "experience": [], "education": [], "projects": []},
                "kb_chunks": 12, "meta": {"total_years_experience": 3}})
        elif path.startswith("/api/entries/"):
            parts = path.split("/")
            entry_id = parts[3]
            try:
                intel = skill_intelligence(entry_id)
            except StopIteration:
                self.send_json({"detail": "no entry"}, 404)
                return
            if path.endswith("/skill-intelligence"):
                self.send_json(intel)
            else:
                blocked = entry_id == "app-0004"
                fixture_spec = {
                    "resume": {
                        "document_type": "resume", "name": "Alex Chen",
                        "contact_lines": ["New York, NY", "alex@example.test"],
                        "sections": [{"name": "SKILLS", "kind": "labeled",
                                      "entries": [], "lines": ["Python, Kubernetes"]}],
                        "coverage_notes": ["MLOps is not evidenced."],
                    },
                    "cover_letter": {
                        "format": "block", "sender_lines": ["New York, NY"],
                        "date": "July 30, 2026", "recipient_lines": ["Hiring Manager"],
                        "salutation": "Dear Hiring Manager,",
                        "paragraphs": ["Grounded application paragraph."],
                        "closing": "Sincerely,", "signature": "Alex Chen",
                    },
                }
                self.send_json({"entry": intel["application"],
                    "resume_html": "<h1>Alex Chen</h1><h2>Experience</h2><p>Grounded work.</p>"
                        if intel["application"].get("has_documents") else "",
                    "cover_letter_html": "<p>Dear Hiring Team,</p>"
                        if intel["application"].get("has_documents") else "",
                    "coverage_notes_html": "", "review_html": "",
                    "review_attempts": ([{"pass": 2, "quality_score": 78,
                        "confidence": 0.83, "ready": False, "blocking_count": 0,
                        "review_html": "<p>The reviewer quality threshold remains blocked.</p>"}]
                        if blocked else []),
                    "ats": ({"rate": 54, "target": 80, "meets_target": False,
                             "gate_basis": "below_target",
                             "missing_hard_skills": ["MLOps"],
                             "matched_hard_skills": ["Python", "Kubernetes"],
                             "supported": {"matched": ["Python", "Kubernetes"],
                                           "missing": [], "rate": 100.0}}
                            if blocked else None),
                    "page_fit": ({"fits": True, "estimated_pages": 1.0} if blocked else None),
                    "findings": [],
                    "compaction": ({"applied": True, "removed_bullets": 2} if blocked else None),
                    "has_spec": blocked, "spec": fixture_spec if blocked else None,
                    "override_eligible": blocked,
                    "skill_intelligence": intel})
        else:
            self.send_json({"detail": "not found"}, 404)

    def do_POST(self):
        path = urlsplit(self.path).path
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else b""
        try:
            request = json.loads(body) if body else {}
        except json.JSONDecodeError:
            request = {}
        if path == "/api/career-intelligence/backfill":
            self.send_json({"run_id": "backfill"})
        elif path == "/api/apply":
            self.send_json({"run_id": "apply"})
        elif path == "/api/screen":
            self.send_json({"run_id": "screen"})
        elif path == "/api/refresh-all":
            self.send_json({"run_id": "refresh-all"})
        elif path.endswith("/skill-intelligence/refresh"):
            self.send_json({"run_id": "skill-refresh"})
        elif path.endswith("/interview-prep"):
            self.send_json({"run_id": "interview-prep", "cached": False})
        elif path.endswith("/draft"):
            self.send_json({"run_id": "draft"})
        elif path.endswith("/refresh"):
            self.send_json({"run_id": "refresh"})
        elif path.endswith("/revise"):
            self.send_json({"run_id": "revise"})
        elif path.endswith("/approve-override"):
            entry_id = path.split("/")[3]
            entry = next((item for item in ENTRIES if item["entry_id"] == entry_id), {})
            entry.update(status="ready_to_submit", human_override=True)
            self.send_json(entry)
        elif path.endswith("/documents"):
            self.send_json({"entry": {"entry_id": path.split("/")[3],
                                      "status": "pending_review"},
                            "page_fit": {"fits": True, "estimated_pages": 1.0},
                            "ats": {"rate": 76, "target": 80, "meets_target": True},
                            "blocking_count": 0, "override_eligible": True})
        elif path.endswith("/status"):
            entry_id = path.split("/")[3]
            entry = next((item for item in ENTRIES if item["entry_id"] == entry_id), {})
            self.send_json({**entry, "status": request.get("status", entry.get("status")),
                            "allowed_statuses": []})
        elif path == "/api/email/sync":
            self.send_json({"run_id": "email"})
        elif path.startswith("/api/email/dismiss/"):
            self.send_json({"read": True})
        else:
            self.send_json({"ok": True})

    def do_PUT(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length:
            self.rfile.read(length)
        self.send_json({"saved": True, "chunks": 14, "meta": {"total_years_experience": 3},
                        "stale_flagged": ["app-0001"], "warnings": []})

    def do_DELETE(self):
        self.send_json({"deleted": True})


if __name__ == "__main__":
    print(f"ApplyAgent browser fixture: http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
