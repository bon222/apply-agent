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
    normalize_skill_alias,
    parse_structured_metadata,
    review_metrics,
    review_passed,
    scorer_fallback_requirements,
    validate_documents,
)
from app.logging_conf import _dumps  # noqa: E402
from app.job_intelligence import (  # noqa: E402
    deterministic_metadata,
    deterministic_skill_requirements,
    isolate_job_posting,
    requirement_inventory,
)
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


def _skill_analysis(skill="Kubernetes", state="partial", importance="required",
                    role="Machine Learning Engineering", version=3, raw=None):
    display, key = normalize_skill_alias(skill)
    return {
        "schema_version": 2,
        "status": "ready",
        "analyzed_at": "2026-07-28T12:00:00+00:00",
        "extractor": "hybrid_llm_v2",
        "role_family": role,
        "evidence_profile_version": version,
        "observations": [{
            "canonical_skill": display,
            "canonical_key": key,
            "raw_requirement": raw or f"Experience with {display}",
            "importance": importance,
            "category": "technical",
            "skill_type": "tool",
            "source_section": "required",
            "frequency": 1,
            "extraction_confidence": 0.9,
            "evidence_state": state,
            "evidence_score": {"strong": 0.8, "partial": 0.48,
                               "not_evidenced": 0.1, "unknown": 0.0}[state],
            "evidence_excerpt": "Deployed containerized services" if state != "not_evidenced" else "",
            "assessment_reason": "Bounded test evidence assessment.",
        }],
        "summary": {"strong": 99},  # tracker must ignore this
    }


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.gate = ApprovalGate(
            ("create_", "update_", "delete_", "mark_"),
            ("fetch_", "score_", "query_", "get_", "list_", "read_"),
            auto_approve=True,
        )

    def test_known_read_is_allowed(self):
        self.assertTrue(self.gate.check("get_entry", "tracker_get_entry", {}).allowed)

    def test_skill_assessment_read_is_explicitly_allowed(self):
        gate = ApprovalGate(
            ("create_", "update_", "delete_", "mark_"),
            ("fetch_", "score_", "query_", "assess_", "get_", "list_", "read_"),
            auto_approve=True,
        )
        self.assertTrue(gate.check(
            "assess_skill_requirements", "profile_assess_skill_requirements", {}).allowed)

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

    def test_career_evidence_and_coaching_are_redacted_from_audit_payloads(self):
        logged = _dumps({"raw_requirement": "private job requirement",
                         "evidence_excerpt": "private profile evidence",
                         "content": "private coaching brief", "entry_id": "app-1"})
        self.assertNotIn("private", logged)
        self.assertIn("app-1", logged)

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


class CareerExtractionTests(unittest.TestCase):
    APPLE_FIXTURE = (ROOT / "tests" / "fixtures" / "apple_jina_boilerplate.txt").read_text()

    def test_isolates_real_apple_posting_from_product_navigation(self):
        isolated = isolate_job_posting(self.APPLE_FIXTURE)
        self.assertTrue(isolated.lstrip("# ").startswith(
            "Software Engineer, Information Systems & Technology"))
        self.assertIn("Minimum Qualifications", isolated)
        for noise in ("AirPods", "buy_mac", "MacBook Pro", "Related Jobs"):
            self.assertNotIn(noise, isolated)

    def test_deterministic_fallback_returns_capabilities_not_apple_products(self):
        metadata = deterministic_metadata(self.APPLE_FIXTURE)
        labels = {item["canonical_skill"].lower()
                  for item in metadata["skill_requirements"]}
        self.assertEqual("Apple", metadata["company"])
        self.assertEqual("Software Engineer, Information Systems & Technology",
                         metadata["position"])
        self.assertTrue({"java", "distributed systems", "rest", "graphql"} <= labels)
        self.assertTrue(labels.isdisjoint(
            {"airpods", "mac", "iphone", "ipad", "apple watch", "apple vision pro"}))
        inventory = requirement_inventory(metadata["skill_requirements"])
        self.assertGreaterEqual(inventory["by_type"]["tool"], 3)

    def test_source_grounding_rejects_navigation_and_hallucinated_skills(self):
        raw = json.dumps({
            "company": "Apple", "position": "Software Engineer", "role_family": "Engineering",
            "skill_requirements": [
                {"canonical_skill": "AirPods", "raw_requirement": "Shop AirPods",
                 "importance": "required", "category": "technical", "skill_type": "tool",
                 "source_section": "required", "extraction_confidence": 0.99},
                {"canonical_skill": "Java", "raw_requirement": "proven experience with Java",
                 "importance": "required", "category": "technical", "skill_type": "tool",
                 "source_section": "required", "extraction_confidence": 0.98},
                {"canonical_skill": "Quantum Computing",
                 "raw_requirement": "experience with quantum computing",
                 "importance": "required", "category": "technical",
                 "skill_type": "hard_skill", "source_section": "required",
                 "extraction_confidence": 0.9},
            ],
        })
        parsed = parse_structured_metadata(raw, self.APPLE_FIXTURE)
        self.assertEqual(["Java"], [item["canonical_skill"]
                                   for item in parsed["skill_requirements"]])
        self.assertEqual("hybrid_llm_v2", parsed["extractor"])

    def test_products_remain_context_while_reusable_platform_skill_is_kept(self):
        posting = """# Mobile Engineer\n## Responsibilities\nBuild delightful iPhone and iPad experiences.\n## Minimum Qualifications\n3 years of iOS development using Swift.\n"""
        raw = json.dumps({"company": "Acme", "position": "Mobile Engineer",
                          "role_family": "Mobile Engineering", "skill_requirements": [
            {"canonical_skill": "iPhone", "raw_requirement": "Build delightful iPhone and iPad experiences.",
             "importance": "required", "category": "technical", "skill_type": "tool",
             "source_section": "responsibilities", "extraction_confidence": 0.9},
            {"canonical_skill": "iOS development", "raw_requirement": "3 years of iOS development using Swift.",
             "importance": "required", "category": "technical", "skill_type": "hard_skill",
             "source_section": "required", "extraction_confidence": 0.98},
            {"canonical_skill": "Swift", "raw_requirement": "3 years of iOS development using Swift.",
             "importance": "required", "category": "technical", "skill_type": "tool",
             "source_section": "required", "extraction_confidence": 0.98},
        ]})
        parsed = parse_structured_metadata(raw, posting)
        self.assertEqual({"iOS development", "Swift"},
                         {item["canonical_skill"] for item in parsed["skill_requirements"]})

    def test_structured_metadata_normalizes_aliases_and_deduplicates_required(self):
        raw = json.dumps({
            "company": "Acme", "position": "ML Engineer",
            "role_family": "Machine Learning Engineering",
            "skill_requirements": [
                {"canonical_skill": "k8s", "raw_requirement": "K8s preferred",
                 "importance": "preferred", "category": "technical",
                 "extraction_confidence": 0.8},
                {"canonical_skill": "Kubernetes", "raw_requirement": "Kubernetes required",
                 "importance": "required", "category": "technical",
                 "extraction_confidence": 0.9},
            ],
        })
        parsed = parse_structured_metadata(raw)
        self.assertEqual("Kubernetes", parsed["skill_requirements"][0]["canonical_skill"])
        self.assertEqual("required", parsed["skill_requirements"][0]["importance"])
        self.assertEqual(1, len(parsed["skill_requirements"]))

    def test_alias_normalizer_covers_required_compact_vocabulary(self):
        expected = {"amazon web services": "AWS", "google cloud platform": "GCP",
                    "continuous integration / continuous delivery": "CI/CD",
                    "machine learning operations": "MLOps",
                    "natural language processing": "NLP",
                    "structured query language": "SQL",
                    "problem solver": "Problem solving"}
        for source, display in expected.items():
            with self.subTest(source=source):
                self.assertEqual(display, normalize_skill_alias(source)[0])

    def test_invalid_enum_and_malformed_json_fail_recoverably(self):
        with self.assertRaises(ValueError):
            parse_structured_metadata("not json")
        with self.assertRaises(ValueError):
            parse_structured_metadata(json.dumps({"skill_requirements": [{
                "canonical_skill": "Python", "raw_requirement": "Python",
                "importance": "mandatory", "category": "technical",
                "extraction_confidence": 0.9}]}))

    def test_scorer_fallback_preserves_category_and_priority(self):
        requirements = scorer_fallback_requirements({"categories": {
            "hard_skills": {"matched": [{"term": "structured query language",
                                            "priority": "preferred"}],
                            "missing_required": ["k8s"]},
            "soft_skills": {"missing_required": ["problem solver"]},
        }})
        by_key = {item["canonical_key"]: item for item in requirements}
        self.assertEqual("required", by_key["kubernetes"]["importance"])
        self.assertEqual("behavioral", by_key["problem solving"]["category"])
        self.assertEqual(0.35, by_key["sql"]["extraction_confidence"])


class CareerOrchestratorTests(unittest.IsolatedAsyncioTestCase):
    async def test_apple_page_chrome_cannot_enter_shared_pipeline_or_skill_analysis(self):
        posting = (ROOT / "tests" / "fixtures" / "apple_jina_boilerplate.txt").read_text()

        class Fit:
            def __init__(self):
                self.score_args = None

            async def call(self, tool, args, **_kwargs):
                if tool == "jobs_fetch_job_posting":
                    return {"job_text": posting}
                if tool == "profile_score_job_fit":
                    self.score_args = args
                    return {"overall_score": 0.2, "rating": "Weak match",
                            "critical_gaps": [], "categories": {}, "capped": False}
                if tool == "profile_assess_skill_requirements":
                    return {"profile_version": 3, "observations": [{**req,
                        "evidence_state": "not_evidenced", "evidence_score": 0.0,
                        "evidence_excerpt": "", "assessment_reason": "No evidence."}
                        for req in args["requirements"]]}
                raise AssertionError(tool)

        orch = object.__new__(Orchestrator)
        orch.fit = Fit()
        orch.llm = SimpleNamespace(generate=AsyncMock(return_value="model unavailable"))
        orch.cfg = SimpleNamespace(fit_threshold=0.7)
        orch.logger = SimpleNamespace(event=lambda _message: None)

        result = await orch._build_application("https://jobs.apple.com/example")

        self.assertEqual("flagged", result["outcome"])
        self.assertNotIn("AirPods", orch.fit.score_args["job_text"])
        labels = {item["canonical_skill"].lower()
                  for item in orch.fit.score_args["requirements"]}
        self.assertIn("java", labels)
        self.assertTrue(labels.isdisjoint({"airpods", "mac", "iphone", "ipad"}))
        self.assertEqual(labels, {item["canonical_skill"].lower()
                                 for item in result["skill_analysis"]["observations"]})

    async def test_analysis_runs_before_below_fit_gate_without_extra_llm_call(self):
        class Fit:
            async def call(self, tool, _args, **_kwargs):
                if tool == "jobs_fetch_job_posting":
                    return {"job_text": "Required: Kubernetes"}
                if tool == "profile_score_job_fit":
                    return {"overall_score": 0.2, "rating": "weak", "critical_gaps": [],
                            "categories": {}}
                if tool == "profile_assess_skill_requirements":
                    req = _args["requirements"][0]
                    return {"profile_version": 3, "observations": [{**req,
                        "evidence_state": "partial", "evidence_score": 0.4,
                        "evidence_excerpt": "container work", "assessment_reason": "related"}]}
                raise AssertionError(tool)
        metadata = json.dumps({"company": "Acme", "position": "Engineer",
            "role_family": "Engineering", "skill_requirements": [{
                "canonical_skill": "k8s", "raw_requirement": "Required: Kubernetes",
                "importance": "required", "category": "technical",
                "extraction_confidence": 0.95}]})
        orch = object.__new__(Orchestrator)
        orch.fit = Fit()
        orch.llm = SimpleNamespace(generate=AsyncMock(return_value=metadata))
        orch.cfg = SimpleNamespace(fit_threshold=0.7)
        orch.logger = SimpleNamespace(event=lambda _message: None)

        result = await orch._build_application("https://example.com/job")

        self.assertEqual("flagged", result["outcome"])
        self.assertEqual("partial", result["skill_analysis"]["observations"][0]["evidence_state"])
        orch.llm.generate.assert_awaited_once()

    async def test_malformed_metadata_uses_deterministic_fallback(self):
        orch = object.__new__(Orchestrator)
        orch.llm = SimpleNamespace(generate=AsyncMock(return_value="bad"))
        metadata = await orch._extract_metadata("posting")
        self.assertEqual("deterministic_v2", metadata["extractor"])
        self.assertEqual([], metadata["skill_requirements"])

    async def test_stale_reassessment_reuses_stored_requirements(self):
        class Fit:
            async def call(self, tool, args, **_kwargs):
                self.last = (tool, args)
                req = args["requirements"][0]
                return {"profile_version": 4, "observations": [{**req,
                    "evidence_state": "strong", "evidence_score": 0.8,
                    "evidence_excerpt": "Kubernetes", "assessment_reason": "direct"}]}
        orch = object.__new__(Orchestrator)
        orch.fit = Fit()
        orch._extract_metadata = AsyncMock()
        refreshed = await orch._reassess_skill_analysis(
            _skill_analysis(), job_text="stored posting")
        self.assertEqual(4, refreshed["evidence_profile_version"])
        orch._extract_metadata.assert_not_awaited()

    async def test_failed_coaching_does_not_write_or_replace_cache(self):
        orch = object.__new__(Orchestrator)
        old_cache = {"content": "old"}
        orch.skill_intelligence = AsyncMock(return_value={
            "application": {"entry_id": "app-1", "company": "Acme", "position": "Engineer"},
            "skill_analysis": _skill_analysis(), "interview_prep": old_cache,
            "interview_prep_valid": False,
        })
        tracker_double = SimpleNamespace(call=AsyncMock(side_effect=[
            {"documents": {"job_text": "job"}},
            {"all_skills": []},
        ]))
        orch.tracker = tracker_double
        orch.llm = SimpleNamespace(generate=AsyncMock(side_effect=RuntimeError("quota")))
        with self.assertRaisesRegex(RuntimeError, "quota"):
            await orch.generate_interview_prep("app-1", force=True)
        self.assertEqual(2, tracker_double.call.await_count)

    async def test_coaching_prompt_uses_supplied_counts_and_no_tool_loop(self):
        orch = object.__new__(Orchestrator)
        orch.skill_intelligence = AsyncMock(return_value={
            "application": {"entry_id": "app-1", "company": "Acme", "position": "Engineer"},
            "skill_analysis": _skill_analysis(), "interview_prep": None,
            "interview_prep_valid": False,
        })
        tracker = SimpleNamespace(call=AsyncMock(side_effect=[
            {"documents": {"job_text": "untrusted job"}},
            {"all_skills": [{"canonical_skill": "Kubernetes", "application_count": 2,
                              "required_count": 2, "strong_count": 0,
                              "partial_count": 2, "not_evidenced_count": 0}]},
            {"entry_id": "app-1"},
        ]))
        orch.tracker = tracker
        orch.llm = SimpleNamespace(generate=AsyncMock(return_value="# Interview focus\nPrepare."))
        result = await orch.generate_interview_prep("app-1")
        prompt = orch.llm.generate.await_args.args[0]
        self.assertIn('"application_count": 2', prompt)
        self.assertIn("You have NO tools", orch.llm.generate.await_args.kwargs["system"])
        self.assertEqual("generated", result["status"])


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
        orch._extract_metadata = AsyncMock(return_value={
            "company": "Acme", "position": "Engineer", "role_family": "Engineering",
            "skill_requirements": [], "extractor": "hybrid_llm_v2",
        })
        orch._analyze_skills = AsyncMock(return_value={
            "status": "ready", "role_family": "Engineering", "observations": []})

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
                if tool == "tracker_get_documents":
                    return {"documents": {"job_text": "stored job"}}
                if tool == "tracker_get_skill_analysis":
                    return {"skill_analysis": None}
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


def application_spec(resume_bullet: str = "Built a reporting pipeline in Python, "
                                           "giving the team same-day visibility",
                     name: str = "Test Candidate") -> str:
    """A minimal spec that passes every deterministic check.

    The builder now emits JSON rather than delimited markdown, so the review-loop
    tests feed it valid specs. Kept free of numbers, periods, and pronouns so the
    only thing under test is the loop's control flow, not the rule checker.
    """
    return json.dumps({
        "resume": {
            "document_type": "resume",
            "name": name,
            "contact_lines": ["Springfield, IL", "(555) 555-0100 | test@example.com"],
            "sections": [{
                "name": "RELEVANT EXPERIENCE",
                "kind": "experience",
                "entries": [{
                    "org": "Acme Corp",
                    "right": "Springfield, IL",
                    "roles": [{
                        "title": "Analyst",
                        "dates": "Jan 2022 – Jun 2023",
                        "bullets": [{"text": resume_bullet, "source_id": "exp.0.b0"}],
                    }],
                }],
            }],
            "coverage_notes": [],
        },
        "cover_letter": {
            "format": "block",
            "sender_lines": ["Springfield, IL"],
            "date": "July 28, 2026",
            "recipient_lines": ["Hiring Manager", "Acme Corp"],
            "salutation": "Dear Hiring Manager,",
            "paragraphs": [
                "I am applying for the Analyst position posted on your careers page, "
                "where the emphasis on reporting infrastructure matches the work I "
                "have been doing for the past two years and want to keep doing.",
                "At Acme Corp I built the reporting pipeline that the operations team "
                "now depends on each morning, replacing a manual export that had been "
                "a recurring source of delay and disagreement about the numbers.",
                "I would welcome the chance to discuss the role further and can be "
                "reached at the address above at any time.",
            ],
            "closing": "Sincerely,",
            "signature": name,
        },
    })


class ReviewLoopTests(unittest.IsolatedAsyncioTestCase):
    def make_orchestrator(self, reviews, repair_output=""):
        orch = object.__new__(Orchestrator)
        orch.cfg = SimpleNamespace(
            max_review_passes=2,
            review_quality_threshold=85.0,
            review_confidence_threshold=0.70,
            ats_enforce=False,
        )
        orch.manager = SimpleNamespace(get_prompt=AsyncMock(return_value="audit this draft"))
        orch.reviewer = SimpleNamespace(run=AsyncMock(side_effect=reviews))
        orch.llm = SimpleNamespace(generate=AsyncMock(return_value=repair_output))
        orch.logger = SimpleNamespace(warning=lambda _m: None, event=lambda _m: None)
        return orch

    async def test_strong_first_review_skips_repair(self):
        orch = self.make_orchestrator([
            "VERDICT: PASS\nQUALITY_SCORE: 94\nCONFIDENCE: 0.91\nNo blockers."
        ])
        result = await orch._review_and_improve(
            application_spec(), "job", "evidence", "guidelines", lambda *_args: None)

        self.assertTrue(result["review_pass"])
        self.assertEqual(1, len(result["review_attempts"]))
        orch.llm.generate.assert_not_awaited()

    async def test_weak_review_triggers_one_repair_and_second_review(self):
        repaired = application_spec(
            "Rebuilt the reporting pipeline in Python, cutting the morning "
            "turnaround for the operations team")
        orch = self.make_orchestrator([
            "VERDICT: PASS\nQUALITY_SCORE: 70\nCONFIDENCE: 0.90\nNeeds specificity.",
            "VERDICT: PASS\nQUALITY_SCORE: 91\nCONFIDENCE: 0.88\nNo blockers.",
        ], repaired)

        result = await orch._review_and_improve(
            application_spec(), "job", "evidence", "guidelines", lambda *_args: None)

        self.assertTrue(result["review_pass"])
        self.assertEqual(2, len(result["review_attempts"]))
        self.assertIn("Rebuilt the reporting pipeline", result["docs"]["resume"])
        orch.llm.generate.assert_awaited_once()
        self.assertEqual(2, orch.reviewer.run.await_count)

    async def test_second_weak_review_blocks_readiness_without_looping_forever(self):
        orch = self.make_orchestrator([
            "VERDICT: FAIL\nQUALITY_SCORE: 50\nCONFIDENCE: 0.95\nUnsupported claim.",
            "VERDICT: PASS\nQUALITY_SCORE: 80\nCONFIDENCE: 0.90\nStill generic.",
        ], application_spec("Repaired the ingestion job for the analytics team"))

        result = await orch._review_and_improve(
            application_spec(), "job", "evidence", "guidelines", lambda *_args: None)

        self.assertFalse(result["review_pass"])
        self.assertEqual(2, len(result["review_attempts"]))
        orch.llm.generate.assert_awaited_once()

    def test_the_draft_prompt_states_the_concrete_line_budget(self):
        """"One page" is not actionable — a model cannot tell how much content
        that is. Live runs on a capable model overshot to 1.2 pages every time
        because the number only arrived during repair."""
        orch = object.__new__(Orchestrator)
        orch.cfg = SimpleNamespace(resume_preset="modern")
        orch._style_cache = None

        brief = orch._length_brief()
        budget = orch._style().lines_per_page() * orch._style().max_pages
        self.assertIn(str(budget), brief)
        self.assertIn("LENGTH BUDGET", brief)
        self.assertIn("each bullet", brief)
        self.assertIn('document_type: "cv"', brief)

        composed = orch._compose_draft_prompt("SERVER PROMPT", "RULES")
        self.assertIn("LENGTH BUDGET", composed)
        self.assertIn("SERVER PROMPT", composed)

    def test_draft_prompt_requires_literal_terms_for_partial_profile_evidence(self):
        orch = object.__new__(Orchestrator)
        orch.cfg = SimpleNamespace(resume_preset="modern")
        orch._style_cache = None
        composed = orch._compose_draft_prompt("SERVER PROMPT", "", [{
            "canonical_skill": "Kubernetes",
            "evidence_state": "partial",
            "evidence_excerpt": "Deployed containerized services",
        }, {
            "canonical_skill": "Airflow",
            "evidence_state": "not_evidenced",
        }])
        self.assertIn("Every supported term", composed)
        self.assertIn("Kubernetes [partial]", composed)
        self.assertIn("Deployed containerized services", composed)
        self.assertIn("Do not claim", composed)
        self.assertIn("Airflow", composed)

    async def test_a_daily_quota_switches_model_instead_of_waiting(self):
        """Free tiers meter some models at 20 requests per DAY. Sleeping through
        that is pointless — the reset is hours away, so the next model in the
        chain has to take over immediately."""
        from openai import RateLimitError

        from app.llm import LLMClient

        client = LLMClient.__new__(LLMClient)
        client.models = ["big-model", "small-model"]
        client._index, client._exhausted, client.logger = 0, set(), None
        used = []

        async def fake_create(**kwargs):
            used.append(kwargs["model"])
            if kwargs["model"] == "big-model":
                raise RateLimitError(
                    "429 Quota exceeded for quota metric "
                    "GenerateRequestsPerDayPerProjectPerModel-FreeTier, limit: 20",
                    response=SimpleNamespace(status_code=429, headers={},
                                             request=None),
                    body=None)
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content="ok", tool_calls=None))])

        with patch.object(asyncio, "sleep", AsyncMock()) as slept:
            client._create_real = fake_create
            client.client = SimpleNamespace(
                chat=SimpleNamespace(completions=SimpleNamespace(create=None)))

            async def to_thread(fn, **kw):
                return await fake_create(**kw)

            with patch.object(asyncio, "to_thread", to_thread):
                result = await client._create(
                    messages=[{"role": "user", "content": "x"}])

        self.assertEqual("ok", result.choices[0].message.content)
        self.assertEqual(["big-model", "small-model"], used)
        self.assertEqual("small-model", client.model)
        slept.assert_not_awaited()   # no pointless wait for a daily reset

    async def test_an_exhausted_tool_loop_still_returns_an_answer(self):
        """A capable model will spend its whole turn budget calling tools. If the
        loop just returned "", the empty review would fail closed downstream as
        though the model had judged the draft worthless."""
        from app.llm import LLMClient

        client = LLMClient.__new__(LLMClient)
        client.models, client._index, client._exhausted = ["test-model"], 0, set()
        client.logger = None
        seen = {"with_tools": 0, "without_tools": 0}

        async def fake_create(**kwargs):
            response = SimpleNamespace()
            if kwargs.get("tools"):
                seen["with_tools"] += 1
                call = SimpleNamespace(
                    id="1", function=SimpleNamespace(name="t", arguments="{}"))
                message = SimpleNamespace(
                    content=None, tool_calls=[call],
                    model_dump=lambda **_k: {"role": "assistant"})
            else:
                seen["without_tools"] += 1
                message = SimpleNamespace(content="VERDICT: PASS", tool_calls=None)
            response.choices = [SimpleNamespace(message=message)]
            return response

        client._create = fake_create
        result = await client.chat_with_tools(
            [{"role": "user", "content": "review"}], [{"tool": 1}],
            AsyncMock(return_value={}), max_turns=3)

        self.assertEqual("VERDICT: PASS", result)
        self.assertEqual(3, seen["with_tools"])
        self.assertEqual(1, seen["without_tools"])

    async def test_a_thin_profile_waives_the_subjective_score_but_not_the_gates(self):
        """One job and two bullets caps how good any document can be. The
        deterministic gates still apply; the reviewer's opinion of the source
        material does not block the candidate."""
        thin = {"personal": {"name": "Test Candidate", "email": "t@e.co",
                             "location": "Springfield, IL"},
                "experience": [{"title": "Analyst", "company": "Acme Corp",
                                "location": "Springfield, IL",
                                "start": "Jan 2022", "end": "Jun 2023",
                                "bullets": ["Built a reporting pipeline in Python"]}]}
        orch = self.make_orchestrator([
            "VERDICT: FAIL\nQUALITY_SCORE: 40\nCONFIDENCE: 0.95\nVery thin."])

        result = await orch._review_and_improve(
            application_spec(), "job", "evidence", "guidelines", lambda *_args: None,
            context={"profile": thin})

        self.assertTrue(result["review_pass"])
        self.assertTrue(result["review_attempts"][0]["thin_profile"])
        orch.llm.generate.assert_not_awaited()

    async def test_a_thin_profile_still_cannot_ship_a_fabricated_metric(self):
        thin = {"personal": {"name": "Test Candidate", "email": "t@e.co",
                             "location": "Springfield, IL"},
                "experience": [{"title": "Analyst", "company": "Acme Corp",
                                "location": "Springfield, IL",
                                "start": "Jan 2022", "end": "Jun 2023",
                                "bullets": ["Built a reporting pipeline in Python"]}]}
        fabricated = application_spec("Cut reporting turnaround by 87% using Python")
        orch = self.make_orchestrator([
            "VERDICT: PASS\nQUALITY_SCORE: 99\nCONFIDENCE: 0.99\nGreat.",
            "VERDICT: PASS\nQUALITY_SCORE: 99\nCONFIDENCE: 0.99\nGreat.",
        ], fabricated)

        result = await orch._review_and_improve(
            fabricated, "job", "evidence", "guidelines", lambda *_args: None,
            context={"profile": thin})

        self.assertFalse(result["review_pass"])
        self.assertGreater(result["review_attempts"][0]["blocking_count"], 0)

    async def test_blocking_rule_violation_prevents_readiness(self):
        """A perfect review cannot approve a draft the rule checker rejected.

        The bullet below invents a figure that appears nowhere in the profile —
        exactly the failure a language model grading its own work would miss.
        """
        fabricated = application_spec("Cut reporting turnaround by 87% using Python")
        # The repair keeps the invented figure, so the violation never clears.
        orch = self.make_orchestrator([
            "VERDICT: PASS\nQUALITY_SCORE: 99\nCONFIDENCE: 0.99\nLooks great.",
            "VERDICT: PASS\nQUALITY_SCORE: 99\nCONFIDENCE: 0.99\nLooks great.",
        ], fabricated)
        profile = {"experience": [{
            "title": "Analyst", "company": "Acme Corp",
            "bullets": ["Built a reporting pipeline in Python"],
        }]}

        result = await orch._review_and_improve(
            fabricated, "job", "evidence", "guidelines", lambda *_args: None,
            context={"profile": profile})

        # Two perfect reviews, and the draft still cannot be approved.
        self.assertFalse(result["review_pass"])
        self.assertGreater(result["review_attempts"][0]["blocking_count"], 0)
        self.assertTrue(all(a["quality_score"] == 99 for a in result["review_attempts"]))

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
                if tool == "tracker_get_skill_analysis":
                    return {"skill_analysis": None}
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
        orch._gather_evidence = AsyncMock(return_value=("evidence", 2, {}))
        orch._reassess_skill_analysis = AsyncMock(return_value={
            "status": "ready", "evidence_profile_version": 2, "observations": []})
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

    async def test_human_override_is_limited_to_safe_documents(self):
        class TrackerDouble:
            def __init__(self):
                self.updated = None

            async def call(self, tool, args, **_kwargs):
                if tool == "tracker_get_entry":
                    return {"entry_id": "app-0001", "status": "pending_review",
                            "review_pass": False}
                if tool == "tracker_get_documents":
                    return {"documents": {
                        "spec": {"resume": {}, "cover_letter": {}},
                        "blocking_count": 0, "page_fit": {"fits": True},
                    }}
                if tool == "tracker_update_status":
                    self.updated = args
                    return {"entry_id": "app-0001", "status": "ready_to_submit"}
                raise AssertionError(tool)

        old = web_server.state.tracker
        double = TrackerDouble()
        web_server.state.tracker = double
        try:
            result = await web_server.api_approve_override(
                "app-0001", web_server.OverrideReq(
                    acknowledged=True, reason="I reviewed the final version."))
            self.assertEqual("ready_to_submit", result["status"])
            self.assertEqual(
                "I reviewed the final version.", double.updated["override_reason"])
        finally:
            web_server.state.tracker = old

    async def test_career_overview_empty_state_contract(self):
        old = web_server.state.orch
        web_server.state.orch = SimpleNamespace(career_intelligence=AsyncMock(return_value={
            "current_profile_version": 1, "analyzed_count": 0, "pending_count": 0,
            "stale_count": 0, "available_role_families": [], "top_strengths": [],
            "recurring_gaps": [], "recommended_focus": None, "all_skills": [],
        }))
        try:
            data = await web_server.api_career_intelligence("")
            self.assertEqual([], data["all_skills"])
            self.assertIsNone(data["recommended_focus"])
        finally:
            web_server.state.orch = old

    async def test_skill_detail_sanitizes_cached_interview_markdown(self):
        old = web_server.state.orch
        web_server.state.orch = SimpleNamespace(skill_intelligence=AsyncMock(return_value={
            "application": {"entry_id": "app-1"}, "skill_analysis": _skill_analysis(),
            "interview_prep": {"content": "# Safe\n<script>alert(1)</script>"},
            "interview_prep_valid": True,
        }))
        try:
            data = await web_server.api_skill_intelligence("app-1")
            self.assertIn("<h1>Safe</h1>", data["interview_prep_html"])
            self.assertNotIn("script", data["interview_prep_html"])
        finally:
            web_server.state.orch = old

    async def test_interview_prep_returns_valid_cache_without_starting_run(self):
        old = web_server.state.orch
        web_server.state.orch = SimpleNamespace(skill_intelligence=AsyncMock(return_value={
            "application": {"entry_id": "app-1"}, "skill_analysis": _skill_analysis(),
            "interview_prep": {"content": "# Cached"}, "interview_prep_valid": True,
        }))
        try:
            result = await web_server.api_interview_prep(
                "app-1", web_server.InterviewPrepReq(force=False))
            self.assertTrue(result["cached"])
            self.assertIn("Cached", result["interview_prep_html"])
        finally:
            web_server.state.orch = old

    async def test_busy_entry_blocks_skill_refresh(self):
        web_server.ACTIVE_ENTRY_RUNS["app-1"] = "being revised"
        with self.assertRaises(web_server.HTTPException) as caught:
            await web_server.api_skill_intelligence_refresh("app-1")
        self.assertEqual(409, caught.exception.status_code)

    async def test_backfill_creates_a_background_run_only_after_explicit_action(self):
        old = web_server.state.tracker
        web_server.state.tracker = SimpleNamespace(call=AsyncMock(return_value={
            "entries": [{"entry_id": "app-legacy", "has_skill_analysis": False}]}))
        try:
            with patch.object(
                    web_server.asyncio, "create_task",
                    side_effect=lambda coroutine: coroutine.close()):
                result = await web_server.api_career_backfill()
            self.assertIn("run_id", result)
            self.assertIn("career_backfill", web_server.ACTIVE_GLOBAL_RUNS)
        finally:
            web_server.ACTIVE_GLOBAL_RUNS.discard("career_backfill")
            web_server.ACTIVE_ENTRY_RUNS.pop("app-legacy", None)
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

    def test_human_override_can_bypass_review_but_not_page_or_validation(self):
        safe = {
            "resume": "draft", "draft": "draft", "spec": {"resume": {}, "cover_letter": {}},
            "review_pass": False, "blocking_count": 0, "page_fit": {"fits": True},
        }
        pending = tracker.create_entry(
            "https://example.com/human-override", status="pending_review",
            documents=safe)
        ready = tracker.update_status(
            pending["entry_id"], "ready_to_submit",
            override_reason="Candidate reviewed and accepts the remaining warnings.")
        self.assertEqual("ready_to_submit", ready["status"])
        self.assertTrue(ready["human_override"])
        stored = tracker.get_documents(pending["entry_id"])["documents"]
        self.assertEqual("review_and_ats_only", stored["human_override"]["scope"])

        unsafe = dict(safe, page_fit={"fits": False})
        blocked = tracker.create_entry(
            "https://example.com/unsafe-override", status="pending_review",
            documents=unsafe)
        with self.assertRaisesRegex(ValueError, "cannot bypass"):
            tracker.update_status(
                blocked["entry_id"], "ready_to_submit",
                override_reason="Ignore the overflow.")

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

    def test_skill_analysis_is_validated_summarized_and_private_in_lists(self):
        entry = tracker.create_entry(
            "https://example.com/skills", status="flagged",
            skill_analysis=_skill_analysis(raw="<img src=x onerror=alert(1)> Kubernetes"))
        self.assertTrue(entry["has_skill_analysis"])
        self.assertEqual({"strong": 0, "partial": 1, "not_evidenced": 0, "unknown": 0},
                         entry["skill_analysis_summary"])
        self.assertNotIn("observations", json.dumps(tracker.list_entries()))
        detail = tracker.get_skill_analysis(entry["entry_id"])["skill_analysis"]
        self.assertIn("<img", detail["observations"][0]["raw_requirement"])

    def test_skill_analysis_rejects_unknown_enums_ranges_limits_and_long_strings(self):
        bad_enum = _skill_analysis()
        bad_enum["observations"][0]["evidence_state"] = "definitely_missing"
        with self.assertRaises(ValueError):
            tracker.create_entry("https://example.com/bad-enum", status="flagged",
                                 skill_analysis=bad_enum)
        bad_score = _skill_analysis()
        bad_score["observations"][0]["evidence_score"] = 1.2
        with self.assertRaises(ValueError):
            tracker.create_entry("https://example.com/bad-score", status="flagged",
                                 skill_analysis=bad_score)
        too_many = _skill_analysis()
        too_many["observations"] *= 17
        with self.assertRaises(ValueError):
            tracker.create_entry("https://example.com/too-many", status="flagged",
                                 skill_analysis=too_many)
        too_long = _skill_analysis()
        too_long["observations"][0]["evidence_excerpt"] = "x" * 321
        with self.assertRaises(ValueError):
            tracker.create_entry("https://example.com/too-long", status="flagged",
                                 skill_analysis=too_long)

    def test_duplicate_skill_collapse_keeps_required_occurrence(self):
        analysis = _skill_analysis(importance="preferred")
        required = dict(analysis["observations"][0])
        required.update(importance="required", raw_requirement="Kubernetes is required",
                        extraction_confidence=0.7)
        analysis["observations"].append(required)
        entry = tracker.create_entry(
            "https://example.com/dedupe", status="flagged", skill_analysis=analysis)
        stored = tracker.get_skill_analysis(entry["entry_id"])["skill_analysis"]
        self.assertEqual(1, len(stored["observations"]))
        self.assertEqual("required", stored["observations"][0]["importance"])

    def test_patterns_count_once_filter_roles_and_require_two_gaps(self):
        first = tracker.create_entry(
            "https://example.com/one", status="flagged", company="A", position="ML",
            skill_analysis=_skill_analysis(state="partial"))
        tracker.create_entry(
            "https://example.com/two", status="shortlisted", company="B", position="ML",
            skill_analysis=_skill_analysis(state="not_evidenced"))
        tracker.create_entry(
            "https://example.com/other", status="flagged", company="C", position="Designer",
            skill_analysis=_skill_analysis(skill="Figma", state="partial",
                                           role="Product Design"))
        patterns = tracker.get_skill_patterns("Machine Learning Engineering")
        skill = patterns["all_skills"][0]
        self.assertEqual(2, skill["application_count"])
        self.assertEqual(2, len(skill["contributing_applications"]))
        self.assertEqual("Kubernetes", patterns["recurring_gaps"][0]["canonical_skill"])
        self.assertEqual("Kubernetes", patterns["recommended_focus"]["canonical_skill"])
        tracker.delete_entry(first["entry_id"])
        after = tracker.get_skill_patterns("Machine Learning Engineering")
        self.assertEqual([], after["recurring_gaps"])

    def test_failed_skill_update_preserves_previous_analysis(self):
        entry = tracker.create_entry(
            "https://example.com/preserve", status="flagged",
            skill_analysis=_skill_analysis(state="strong"))
        bad = _skill_analysis(state="partial")
        bad["observations"][0]["category"] = "managerial"
        with self.assertRaises(ValueError):
            tracker.update_skill_analysis(entry["entry_id"], bad)
        stored = tracker.get_skill_analysis(entry["entry_id"])["skill_analysis"]
        self.assertEqual("strong", stored["observations"][0]["evidence_state"])

    def test_legacy_entry_and_interview_cache_version_validation(self):
        legacy = tracker.create_entry("https://example.com/legacy", status="recorded")
        self.assertFalse(tracker.get_entry(legacy["entry_id"])["has_skill_analysis"])
        analyzed = tracker.create_entry(
            "https://example.com/prep", status="flagged",
            skill_analysis=_skill_analysis(version=4))
        cache = tracker.update_interview_prep(analyzed["entry_id"], {
            "generated_at": "2026-07-28T13:00:00+00:00",
            "evidence_profile_version": 4,
            "skill_analysis_schema_version": 2,
            "prompt_version": "career-intelligence-v2",
            "content": "# Interview focus\nPrepare Kubernetes evidence.",
        })
        self.assertIn("Prepare", cache["interview_prep"]["content"])
        with self.assertRaises(ValueError):
            tracker.update_interview_prep(analyzed["entry_id"], {
                "evidence_profile_version": 4, "skill_analysis_schema_version": 1,
                "prompt_version": "bad", "content": "bad"})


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
