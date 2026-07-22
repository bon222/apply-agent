"""Focused regression tests for ApplyAgent's trust and state boundaries."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "applyagent-client"
JOBS = ROOT / "server-jobs"
sys.path.insert(0, str(CLIENT))

from app.approvals import ApprovalGate  # noqa: E402
from config import load_config  # noqa: E402
from app.orchestrator import (  # noqa: E402
    Orchestrator,
    _match_entry,
    _matching_entries,
    canonical_job_url,
    contact_domain_from_url,
    review_metrics,
    review_passed,
    validate_documents,
)
from app.logging_conf import _dumps  # noqa: E402
from web.sanitization import sanitize_html  # noqa: E402
from web import server as web_server  # noqa: E402


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


tracker = _load_module("tracker_stub_for_tests", CLIENT / "servers" / "tracker_stub.py")
jobs = _load_module("jobs_server_for_tests", JOBS / "jobs_server.py")


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.gate = ApprovalGate(
            ("create_", "update_", "delete_", "mark_"),
            ("fetch_", "score_", "query_", "get_", "list_", "read_"),
            auto_approve=True,
        )

    def test_known_read_is_allowed(self):
        self.assertTrue(self.gate.check("get_entry", "tracker_get_entry", {}).allowed)

    def test_known_write_can_be_auto_approved_for_web(self):
        self.assertTrue(self.gate.check("update_status", "tracker_update_status", {}).allowed)

    def test_unknown_verb_fails_closed_even_in_auto_mode(self):
        decision = self.gate.check("submit_application", "jobs_submit_application", {})
        self.assertFalse(decision.allowed)
        self.assertIn("not covered", decision.reason)


class ConfigPrivacyTests(unittest.TestCase):
    def test_remote_llm_requires_explicit_pii_acknowledgement(self):
        env = {"LLM_BASE_URL": "https://llm.example/v1", "LLM_MODEL": "model",
               "REMOTE_LLM_PII_ACK": "0"}
        with patch.dict(os.environ, env, clear=False), self.assertRaises(RuntimeError):
            load_config()

    def test_local_llm_needs_no_remote_acknowledgement(self):
        env = {"LLM_BASE_URL": "http://127.0.0.1:11434/v1", "LLM_MODEL": "model",
               "REMOTE_LLM_PII_ACK": "0"}
        with patch.dict(os.environ, env, clear=False):
            self.assertEqual("model", load_config().llm_model)

    def test_review_pass_count_is_bounded(self):
        env = {"LLM_BASE_URL": "http://127.0.0.1:11434/v1", "LLM_MODEL": "model",
               "MAX_REVIEW_PASSES": "4"}
        with patch.dict(os.environ, env, clear=False), self.assertRaisesRegex(
                RuntimeError, "between 1 and 3"):
            load_config()


class SanitizationTests(unittest.TestCase):
    def test_active_html_and_dangerous_links_are_removed(self):
        raw = ('<p>Hello <strong>world</strong></p><script>alert(1)</script>'
               '<img src=x onerror=alert(2)><a href="javascript:alert(3)" '
               'onclick="alert(4)">bad</a><a href="https://example.com">ok</a>')
        clean = sanitize_html(raw)
        self.assertIn("<strong>world</strong>", clean)
        self.assertIn('href="https://example.com"', clean)
        self.assertNotIn("<script", clean)
        self.assertNotIn("<img", clean)
        self.assertNotIn("javascript:", clean)
        self.assertNotIn("onclick", clean)

    def test_email_content_is_redacted_from_audit_payloads(self):
        logged = _dumps({"subject": "Interview", "body": "private message",
                         "from_email": "recruiter@example.com", "id": "msg-1"})
        self.assertNotIn("Interview", logged)
        self.assertNotIn("private message", logged)
        self.assertNotIn("recruiter@example.com", logged)
        self.assertIn("msg-1", logged)

    def test_revision_notes_are_redacted_from_audit_payloads(self):
        logged = _dumps({"entry_id": "app-1", "note": "Include my private salary",
                         "edit_notes": "Mention confidential client work"})
        self.assertIn("app-1", logged)
        self.assertNotIn("private salary", logged)
        self.assertNotIn("confidential client", logged)

    def test_print_page_escapes_dynamic_title(self):
        page = web_server._page('<script>alert(1)</script>', "<p>safe</p>", "")
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)


class RunRegistryTests(unittest.TestCase):
    def test_completed_runs_are_evicted_at_the_bound(self):
        old = dict(web_server.RUNS)
        web_server.RUNS.clear()
        try:
            with patch.object(web_server, "_MAX_RUNS", 2):
                first = web_server._new_run("queued")
                web_server.RUNS[first]["status"] = "done"
                second = web_server._new_run("queued")
                third = web_server._new_run("queued")
                self.assertNotIn(first, web_server.RUNS)
                self.assertIn(second, web_server.RUNS)
                self.assertIn(third, web_server.RUNS)
        finally:
            web_server.RUNS.clear()
            web_server.RUNS.update(old)

    def test_browser_write_origin_must_match_local_request(self):
        request = SimpleNamespace(
            url=SimpleNamespace(scheme="http", netloc="127.0.0.1:8765"))
        self.assertTrue(web_server._origin_allowed(None, request))
        self.assertTrue(web_server._origin_allowed("http://127.0.0.1:8765", request))
        self.assertFalse(web_server._origin_allowed("https://malicious.example", request))

    def test_running_jobs_are_never_evicted_at_the_bound(self):
        old = dict(web_server.RUNS)
        web_server.RUNS.clear()
        try:
            with patch.object(web_server, "_MAX_RUNS", 1):
                first = web_server._new_run("working")
                with self.assertRaises(web_server.HTTPException) as caught:
                    web_server._new_run("queued")
                self.assertEqual(503, caught.exception.status_code)
                self.assertIn(first, web_server.RUNS)
        finally:
            web_server.RUNS.clear()
            web_server.RUNS.update(old)


class OrchestratorPolicyTests(unittest.TestCase):
    def test_company_domain_match_must_be_unique(self):
        entries = [
            {"entry_id": "one", "company": "Google", "contact_domain": ""},
            {"entry_id": "two", "company": "Google Cloud", "contact_domain": ""},
        ]
        self.assertEqual(2, len(_matching_entries("careers.google.com", entries)))
        self.assertIsNone(_match_entry("careers.google.com", entries))

    def test_domain_matching_uses_labels_not_substrings(self):
        entries = [{"entry_id": "one", "company": "Art", "contact_domain": ""}]
        self.assertEqual([], _matching_entries("department.com", entries))

    def test_posting_contact_domain_matches_authenticated_parent_domain(self):
        self.assertEqual(
            "careers.google.com",
            contact_domain_from_url("HTTPS://Careers.Google.com:443/jobs/42#apply"),
        )
        args = Orchestrator._base_args({
            "url": "https://careers.google.com/jobs/42",
            "company": "Google", "position": "Engineer",
            "score": 0.9, "rating": "strong",
        }, "pending_review", "awaiting review")
        self.assertEqual("careers.google.com", args["contact_domain"])
        entries = [{
            "entry_id": "one", "company": "Google",
            "contact_domain": "careers.google.com",
        }]
        self.assertEqual(entries, _matching_entries("google.com", entries))

    def test_contact_domain_relation_respects_label_boundaries(self):
        entries = [{
            "entry_id": "one", "company": "Unknown",
            "contact_domain": "jobs.example.com",
        }]
        self.assertEqual([], _matching_entries("notexample.com", entries))

    def test_review_requires_explicit_verdict(self):
        self.assertTrue(review_passed("PASS\nNo blocking issues."))
        self.assertFalse(review_passed("No failures were found."))
        self.assertFalse(review_passed("FAIL\nUnsupported metric."))

    def test_review_metrics_parse_quality_and_percentage_confidence(self):
        metrics = review_metrics(
            "VERDICT: PASS\nQUALITY_SCORE: 91\nCONFIDENCE: 87%\nNo blockers.")
        self.assertTrue(metrics["verdict_pass"])
        self.assertEqual(91.0, metrics["quality_score"])
        self.assertAlmostEqual(0.87, metrics["confidence"])

    def test_review_metrics_fail_closed_when_scores_are_missing(self):
        metrics = review_metrics("VERDICT: PASS\nLooks fine.")
        self.assertTrue(metrics["verdict_pass"])
        self.assertEqual(0.0, metrics["quality_score"])
        self.assertEqual(0.0, metrics["confidence"])

    def test_both_documents_are_required(self):
        with self.assertRaises(ValueError):
            validate_documents({"resume": "# Name", "cover_letter": ""})

    def test_job_url_identity_normalizes_cosmetic_differences(self):
        self.assertEqual(
            canonical_job_url("HTTPS://Example.COM:443/jobs/42/#details"),
            canonical_job_url("https://example.com/jobs/42"),
        )
        self.assertNotEqual(
            canonical_job_url("https://example.com/jobs?id=1"),
            canonical_job_url("https://example.com/jobs?id=2"),
        )

    def test_job_url_identity_rejects_credentials(self):
        with self.assertRaises(ValueError):
            canonical_job_url("https://user:secret@example.com/job")


class ShortlistDraftTests(unittest.IsolatedAsyncioTestCase):
    async def test_bulk_screen_deduplicates_canonical_urls_before_work(self):
        class TrackerDouble:
            async def call(self, tool, _args, **_kwargs):
                self.last_tool = tool
                return {"entries": [{
                    "entry_id": "app-0009", "status": "flagged",
                    "job_url": "https://example.com/jobs/9",
                }]}

        orch = object.__new__(Orchestrator)
        orch.tracker = TrackerDouble()
        orch.cfg = SimpleNamespace(bulk_concurrency=2, fit_threshold=0.75)
        orch.logger = SimpleNamespace(event=lambda _message: None)
        orch.fit = SimpleNamespace(spawn=lambda _name: (_ for _ in ()).throw(
            AssertionError("existing URL should not spawn a screening agent")))

        result = await orch.screen([
            "HTTPS://Example.com:443/jobs/9/#one",
            "https://example.com/jobs/9#two",
        ])

        self.assertEqual(1, result["count"])
        self.assertEqual(1, result["existing"])

    async def test_bulk_screen_records_posting_contact_domain(self):
        class TrackerDouble:
            def __init__(self):
                self.created = None

            async def call(self, tool, args, **_kwargs):
                if tool == "tracker_list_entries":
                    return {"entries": []}
                if tool == "tracker_create_entry":
                    self.created = args
                    return {"entry_id": "app-0001"}
                raise AssertionError(tool)

        class FitDouble:
            async def call(self, tool, _args):
                if tool == "jobs_fetch_job_posting":
                    return {"job_text": "A" * 250}
                if tool == "profile_score_job_fit":
                    return {"overall_score": 0.9, "rating": "strong", "critical_gaps": []}
                raise AssertionError(tool)

        tracker_double = TrackerDouble()
        orch = object.__new__(Orchestrator)
        orch.tracker = tracker_double
        orch.cfg = SimpleNamespace(bulk_concurrency=2, fit_threshold=0.75)
        orch.logger = SimpleNamespace(event=lambda _message: None)
        orch.fit = SimpleNamespace(spawn=lambda _name: FitDouble())
        orch._extract_role = AsyncMock(return_value=("Acme", "Engineer"))

        result = await orch.screen(["https://Careers.Acme.test/jobs/7"])

        self.assertEqual(1, result["shortlisted"])
        self.assertEqual("careers.acme.test", tracker_double.created["contact_domain"])

    async def test_apply_headless_returns_existing_entry_without_drafting(self):
        class TrackerDouble:
            async def call(self, tool, _args, **_kwargs):
                self.last_tool = tool
                return {"entries": [{
                    "entry_id": "app-0003", "status": "shortlisted",
                    "job_url": "https://EXAMPLE.com/jobs/3/#overview",
                }]}

        orch = object.__new__(Orchestrator)
        orch.tracker = TrackerDouble()
        orch._build_application = AsyncMock()

        result = await orch.apply_headless("https://example.com/jobs/3")

        self.assertEqual("existing", result["status"])
        self.assertEqual("app-0003", result["entry_id"])
        orch._build_application.assert_not_awaited()

    async def test_shortlist_draft_updates_existing_entry_without_creating_one(self):
        class TrackerDouble:
            def __init__(self):
                self.calls = []

            async def call(self, tool, args, **_kwargs):
                self.calls.append((tool, args))
                if tool == "tracker_get_entry":
                    return {"entry_id": "app-0007", "status": "shortlisted",
                            "job_url": "https://example.com/job",
                            "company": "Example", "position": "Engineer"}
                if tool == "tracker_update_documents":
                    return {"entry_id": args["entry_id"], "status": args["status"]}
                raise AssertionError(f"unexpected tool call: {tool}")

        tracker_double = TrackerDouble()
        orch = object.__new__(Orchestrator)
        orch.tracker = tracker_double
        orch.logger = SimpleNamespace(event=lambda _message: None)
        orch._build_application = AsyncMock(return_value={
            "outcome": "drafted", "url": "https://example.com/job",
            "company": "Example", "position": "Engineer", "score": 0.88,
            "rating": "strong", "gaps": [], "capped": False,
            "docs": {"resume": "resume", "cover_letter": "cover", "coverage_notes": ""},
            "combined": "resume\n\ncover", "review": "PASS", "review_pass": True,
            "job_text": "job", "evidence": "evidence", "profile_version": 3,
        })

        result = await orch.draft_shortlisted("app-0007")

        self.assertEqual("app-0007", result["entry_id"])
        self.assertEqual("pending_review", result["status"])
        tools = [tool for tool, _args in tracker_double.calls]
        self.assertNotIn("tracker_create_entry", tools)
        update = next(args for tool, args in tracker_double.calls
                      if tool == "tracker_update_documents")
        self.assertEqual("app-0007", update["entry_id"])
        self.assertEqual("draft", update["status_source"])


class ReviewLoopTests(unittest.IsolatedAsyncioTestCase):
    def make_orchestrator(self, reviews, repair_output=""):
        orch = object.__new__(Orchestrator)
        orch.cfg = SimpleNamespace(
            max_review_passes=2,
            review_quality_threshold=85.0,
            review_confidence_threshold=0.70,
        )
        orch.manager = SimpleNamespace(get_prompt=AsyncMock(return_value="audit this draft"))
        orch.reviewer = SimpleNamespace(run=AsyncMock(side_effect=reviews))
        orch.llm = SimpleNamespace(generate=AsyncMock(return_value=repair_output))
        return orch

    async def test_strong_first_review_skips_repair(self):
        orch = self.make_orchestrator([
            "VERDICT: PASS\nQUALITY_SCORE: 94\nCONFIDENCE: 0.91\nNo blockers."
        ])
        result = await orch._review_and_improve(
            {"resume": "resume", "cover_letter": "cover", "coverage_notes": ""},
            "job", "evidence", "guidelines", lambda *_args: None)

        self.assertTrue(result["review_pass"])
        self.assertEqual(1, len(result["review_attempts"]))
        orch.llm.generate.assert_not_awaited()

    async def test_weak_review_triggers_one_repair_and_second_review(self):
        repaired = """<<<RESUME>>>
improved resume
<<<COVER_LETTER>>>
improved cover
<<<COVERAGE_NOTES>>>
none"""
        orch = self.make_orchestrator([
            "VERDICT: PASS\nQUALITY_SCORE: 70\nCONFIDENCE: 0.90\nNeeds specificity.",
            "VERDICT: PASS\nQUALITY_SCORE: 91\nCONFIDENCE: 0.88\nNo blockers.",
        ], repaired)

        result = await orch._review_and_improve(
            {"resume": "resume", "cover_letter": "cover", "coverage_notes": ""},
            "job", "evidence", "guidelines", lambda *_args: None)

        self.assertTrue(result["review_pass"])
        self.assertEqual(2, len(result["review_attempts"]))
        self.assertEqual("improved resume", result["docs"]["resume"])
        orch.llm.generate.assert_awaited_once()
        self.assertEqual(2, orch.reviewer.run.await_count)

    async def test_second_weak_review_blocks_readiness_without_looping_forever(self):
        repaired = """<<<RESUME>>>
repaired resume
<<<COVER_LETTER>>>
repaired cover
<<<COVERAGE_NOTES>>>
none"""
        orch = self.make_orchestrator([
            "VERDICT: FAIL\nQUALITY_SCORE: 50\nCONFIDENCE: 0.95\nUnsupported claim.",
            "VERDICT: PASS\nQUALITY_SCORE: 80\nCONFIDENCE: 0.90\nStill generic.",
        ], repaired)

        result = await orch._review_and_improve(
            {"resume": "resume", "cover_letter": "cover", "coverage_notes": ""},
            "job", "evidence", "guidelines", lambda *_args: None)

        self.assertFalse(result["review_pass"])
        self.assertEqual(2, len(result["review_attempts"]))
        orch.llm.generate.assert_awaited_once()

    async def test_failed_refresh_cannot_restore_ready_status(self):
        class TrackerDouble:
            def __init__(self):
                self.update = None

            async def call(self, tool, args, **_kwargs):
                if tool == "tracker_get_entry":
                    return {"entry_id": "app-1", "status": "ready_to_submit",
                            "job_url": "https://example.com/job"}
                if tool == "tracker_get_documents":
                    return {"documents": {"job_text": "job", "resume": "old"}}
                if tool == "tracker_update_documents":
                    self.update = args
                    return {"entry_id": "app-1", "status": args["status"]}
                raise AssertionError(f"unexpected call: {tool}")

        tracker_double = TrackerDouble()
        orch = object.__new__(Orchestrator)
        orch.tracker = tracker_double
        orch.fit = SimpleNamespace(call=AsyncMock(return_value={
            "overall_score": 0.9, "rating": "strong"}))
        orch.cfg = SimpleNamespace(fit_threshold=0.7)
        orch.logger = SimpleNamespace(event=lambda _message: None)
        orch._gather_evidence = AsyncMock(return_value=("evidence", 2))
        orch._draft_and_review = AsyncMock(return_value={
            "docs": {"resume": "new", "cover_letter": "cover"},
            "combined": "new\ncover", "review": "VERDICT: FAIL",
            "review_pass": False, "review_quality_score": 70,
            "review_confidence": 0.9, "review_attempts": [],
        })

        result = await orch.refresh_entry("app-1", status_after="ready_to_submit")

        self.assertEqual("pending_review", result["status"])
        self.assertEqual("pending_review", tracker_double.update["status"])


class WebStatusTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        web_server.ACTIVE_ENTRY_RUNS.clear()
        web_server.ACTIVE_URL_RUNS.clear()
        web_server.ACTIVE_GLOBAL_RUNS.clear()

    def tearDown(self):
        web_server.ACTIVE_ENTRY_RUNS.clear()
        web_server.ACTIVE_URL_RUNS.clear()
        web_server.ACTIVE_GLOBAL_RUNS.clear()

    async def test_dashboard_api_rejects_a_lifecycle_skip(self):
        class TrackerDouble:
            def __init__(self):
                self.calls = []

            async def call(self, tool, args, **_kwargs):
                self.calls.append((tool, args))
                if tool == "tracker_get_entry":
                    return {"entry_id": "app-0001", "status": "pending_review",
                            "allowed_statuses": []}
                raise AssertionError("status update should not be called")

        old = web_server.state.tracker
        double = TrackerDouble()
        web_server.state.tracker = double
        try:
            with self.assertRaises(web_server.HTTPException) as caught:
                await web_server.api_status(
                    "app-0001", web_server.StatusReq(status="offer"))
            self.assertEqual(409, caught.exception.status_code)
            self.assertEqual(["tracker_get_entry"], [name for name, _ in double.calls])
        finally:
            web_server.state.tracker = old

    async def test_refresh_rejects_current_draft_before_starting_background_work(self):
        class TrackerDouble:
            async def call(self, tool, _args, **_kwargs):
                self.last_tool = tool
                return {"entry_id": "app-0001", "status": "pending_review",
                        "needs_update": False}

        old = web_server.state.tracker
        web_server.state.tracker = TrackerDouble()
        try:
            with self.assertRaises(web_server.HTTPException) as caught:
                await web_server.api_refresh("app-0001")
            self.assertEqual(409, caught.exception.status_code)
            self.assertNotIn("app-0001", web_server.ACTIVE_ENTRY_RUNS)
        finally:
            web_server.state.tracker = old

    async def test_busy_entry_rejects_status_change(self):
        web_server.ACTIVE_ENTRY_RUNS["app-0001"] = "being revised"
        with self.assertRaises(web_server.HTTPException) as caught:
            await web_server.api_status(
                "app-0001", web_server.StatusReq(status="ready_to_submit"))
        self.assertEqual(409, caught.exception.status_code)
        self.assertIn("being revised", caught.exception.detail)

    async def test_approval_is_blocked_when_automated_review_did_not_clear_gate(self):
        class TrackerDouble:
            async def call(self, tool, _args, **_kwargs):
                if tool == "tracker_get_entry":
                    return {"entry_id": "app-0001", "status": "pending_review",
                            "review_pass": False, "review_quality_score": 79,
                            "review_confidence": 0.9}
                raise AssertionError("blocked approval must not update status")

        old = web_server.state.tracker
        web_server.state.tracker = TrackerDouble()
        try:
            with self.assertRaises(web_server.HTTPException) as caught:
                await web_server.api_approve("app-0001")
            self.assertEqual(409, caught.exception.status_code)
            self.assertIn("quality gate", caught.exception.detail)
        finally:
            web_server.state.tracker = old


class TrackerContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tracker.DB_PATH = str(Path(self.tmp.name) / "tracker.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_unknown_status_is_rejected(self):
        with self.assertRaises(ValueError):
            tracker.create_entry("https://example.com/job", status="teleported")

    def test_malformed_job_url_is_rejected(self):
        for url in ("javascript:alert(1)", "/relative/job", "https:///missing-host"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                tracker.create_entry(url, status="recorded")

    def test_duplicate_job_url_is_rejected_at_the_storage_boundary(self):
        first = tracker.create_entry(
            "HTTPS://Example.com:443/job/42/#details", status="recorded")
        with self.assertRaisesRegex(ValueError, first["entry_id"]):
            tracker.create_entry("https://example.com/job/42", status="recorded")

    def test_employer_outcome_cannot_be_an_initial_status(self):
        with self.assertRaises(ValueError):
            tracker.create_entry(
                "https://example.com/job", status="offer",
                documents={"resume": "draft", "draft": "draft"})

    def test_ready_status_requires_documents(self):
        with self.assertRaises(ValueError):
            tracker.create_entry("https://example.com/job", status="ready_to_submit")
        entry = tracker.create_entry("https://example.com/job", status="flagged")
        with self.assertRaises(ValueError):
            tracker.update_status(entry["entry_id"], "submitted")

    def test_review_blocked_draft_cannot_become_ready(self):
        documents = {"resume": "draft", "draft": "draft", "review_pass": False,
                     "review_quality_score": 78, "review_confidence": 0.9}
        with self.assertRaisesRegex(ValueError, "review gate"):
            tracker.create_entry(
                "https://example.com/blocked-ready", status="ready_to_submit",
                documents=documents)

        pending = tracker.create_entry(
            "https://example.com/blocked-pending", status="pending_review",
            documents=documents)
        with self.assertRaisesRegex(ValueError, "review gate"):
            tracker.update_status(pending["entry_id"], "ready_to_submit")

    def test_corrupt_database_is_not_silently_replaced(self):
        Path(tracker.DB_PATH).write_text("{broken", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            tracker.list_entries()

    def test_revision_can_update_documents_and_status_atomically(self):
        entry = tracker.create_entry(
            "https://example.com/job", status="pending_review",
            documents={"resume": "old", "draft": "old"})
        updated = tracker.update_documents(
            entry["entry_id"], {"resume": "new", "draft": "new"},
            status="pending_review", status_source="revision", note="revise")
        self.assertEqual("pending_review", updated["status"])
        self.assertEqual(1, len(updated["versions"]))

    def test_archived_draft_history_is_bounded(self):
        entry = tracker.create_entry(
            "https://example.com/job", status="pending_review",
            documents={"resume": "v0", "draft": "v0"})
        with patch.object(tracker, "MAX_VERSIONS", 2):
            for i in range(1, 5):
                tracker.update_documents(
                    entry["entry_id"], {"resume": f"v{i}", "draft": f"v{i}"})
        current = tracker.get_entry(entry["entry_id"])
        self.assertEqual(2, len(current["versions"]))

    def test_status_changes_follow_the_application_lifecycle(self):
        entry = tracker.create_entry(
            "https://example.com/job", status="pending_review",
            documents={"resume": "draft", "draft": "draft"})
        with self.assertRaises(ValueError):
            tracker.update_status(entry["entry_id"], "offer")

        ready = tracker.update_status(entry["entry_id"], "ready_to_submit")
        self.assertEqual(["submitted"], ready["allowed_statuses"])
        tracker.update_status(entry["entry_id"], "submitted")
        interviewing = tracker.update_status(
            entry["entry_id"], "interviewing", source="email")
        self.assertEqual(["offer", "declined", "ghosted"],
                         interviewing["allowed_statuses"])
        with self.assertRaises(ValueError):
            tracker.update_status(entry["entry_id"], "submitted")

    def test_flagged_and_rejected_records_have_explicit_recovery_paths(self):
        flagged = tracker.create_entry("https://example.com/flagged", status="flagged")
        shortlisted = tracker.update_status(flagged["entry_id"], "shortlisted")
        self.assertEqual("shortlisted", shortlisted["status"])

        pending = tracker.create_entry(
            "https://example.com/rejected", status="pending_review",
            documents={"resume": "draft", "draft": "draft"})
        rejected = tracker.update_status(pending["entry_id"], "rejected")
        reopened = tracker.update_status(rejected["entry_id"], "pending_review")
        self.assertEqual("pending_review", reopened["status"])
        self.assertEqual(
            "draft", tracker.get_documents(reopened["entry_id"])["documents"]["resume"])

    def test_drafting_promotes_shortlist_record_in_place(self):
        entry = tracker.create_entry(
            "https://example.com/job", status="shortlisted", score=0.8)
        updated = tracker.update_documents(
            entry["entry_id"], {"resume": "draft", "draft": "draft"},
            status="pending_review", status_source="draft",
            reason="awaiting review")
        self.assertEqual(entry["entry_id"], updated["entry_id"])
        self.assertEqual("pending_review", updated["status"])
        self.assertEqual("awaiting review", updated["reason"])
        self.assertEqual(1, tracker.list_entries()["count"])

    def test_submitted_entries_are_not_marked_as_refreshable_drafts(self):
        pending = tracker.create_entry(
            "https://example.com/pending", status="pending_review",
            documents={"resume": "draft", "draft": "draft"})
        submitted = tracker.create_entry(
            "https://example.com/submitted", status="pending_review",
            documents={"resume": "sent", "draft": "sent"})
        tracker.update_status(submitted["entry_id"], "ready_to_submit")
        tracker.update_status(submitted["entry_id"], "submitted")

        flagged = tracker.mark_needs_update()

        self.assertEqual([pending["entry_id"]], flagged["flagged"])
        self.assertFalse(tracker.get_entry(submitted["entry_id"])["needs_update"])


class UrlSafetyTests(unittest.IsolatedAsyncioTestCase):
    async def test_loopback_and_private_ips_are_rejected(self):
        with patch.object(jobs, "_ALLOW_PRIVATE", False):
            for url in ("http://127.0.0.1/job", "http://10.0.0.4/job",
                        "http://169.254.169.254/latest/meta-data"):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    await jobs._validate_public_url(url)

    async def test_private_urls_can_be_enabled_only_for_local_fixtures(self):
        with patch.object(jobs, "_ALLOW_PRIVATE", True):
            await jobs._validate_public_url("http://127.0.0.1:9000/job")

    async def test_redirect_to_private_network_is_rejected(self):
        def handler(request):
            return jobs.httpx.Response(
                302, headers={"location": "http://127.0.0.1/private"}, request=request)
        transport = jobs.httpx.MockTransport(handler)
        async with jobs.httpx.AsyncClient(transport=transport) as client:
            with patch.object(jobs, "_ALLOW_PRIVATE", False), self.assertRaises(ValueError):
                await jobs._get_public(client, "http://93.184.216.34/job")

    async def test_oversized_response_is_rejected(self):
        def handler(request):
            return jobs.httpx.Response(
                200, content=b"x" * (jobs._MAX_CONTENT_BYTES + 1), request=request)
        transport = jobs.httpx.MockTransport(handler)
        async with jobs.httpx.AsyncClient(transport=transport) as client:
            with patch.object(jobs, "_ALLOW_PRIVATE", False), self.assertRaises(ValueError):
                await jobs._get_public(client, "http://93.184.216.34/job")


if __name__ == "__main__":
    unittest.main()
