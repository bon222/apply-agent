"""Static presentation-layer regressions for the framework-free web client."""
from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "applyagent-client" / "web" / "static" / "index.html"


class WebPresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")
        match = re.search(r"<script>([\s\S]*?)</script>", cls.html)
        if not match:
            raise AssertionError("inline application script is missing")
        cls.javascript = match.group(1)

    def test_inline_javascript_parses(self):
        result = subprocess.run(
            ["node", "--check", "-"], input=self.javascript, text=True,
            capture_output=True, check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr)

    def test_intent_based_navigation_and_accessible_dialog_are_present(self):
        for view in ("overview", "applications", "new", "bulk", "career", "profile"):
            self.assertIn(f'data-view="{view}"', self.html)
        self.assertIn('<main id="main-content"', self.html)
        self.assertIn('<dialog id="confirm-dialog"', self.html)
        self.assertIn('aria-live="polite"', self.html)
        self.assertIn('prefers-reduced-motion: reduce', self.html)

    def test_click_handlers_are_not_attached_to_noninteractive_containers(self):
        offenders = re.findall(
            r"<(?:div|span|tr|th)\b[^>]*\bonclick=", self.html, flags=re.IGNORECASE,
        )
        self.assertEqual([], offenders)

    def test_every_existing_web_workflow_route_remains_reachable(self):
        routes = (
            "/api/apply", "/api/screen", "/api/refresh-all", "/api/email/sync",
            "/api/career-intelligence", "/api/profile", "/skill-intelligence/refresh",
            "/interview-prep", "/draft", "/refresh", "/revise", "/status",
            "/print/", "resume.docx", "cover-letter.docx", "resume.txt",
            "/documents", "/approve-override",
        )
        for route in routes:
            with self.subTest(route=route):
                self.assertIn(route, self.html)
        for action in ("approve", "reject", "submitted", "shortlist", "reopen"):
            with self.subTest(action=action):
                self.assertIn(f"'{action}'", self.javascript)

    def test_human_edit_and_bounded_override_controls_are_present(self):
        for marker in (
            "Edit content directly",
            "Save and recheck",
            "Override ATS/reviewer gate",
            "cannot bypass deterministic provenance checks",
            "currentDetail.spec",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.html)

    def test_profile_save_preserves_unexposed_schema_sections(self):
        self.assertIn("const doc={...profileDoc,personal:{...(profileDoc.personal||{})}",
                      self.javascript)
        for section in ("coursework", "awards", "activities", "publications",
                        "certifications", "languages", "memberships", "conferences"):
            self.assertIn(f"'{section}'", self.javascript)

    def test_generated_document_preview_contract_is_unchanged(self):
        for marker in ("resume_page_html", "cover_letter_page_html", "document_css",
                       "page-scroll", "injectDocCss"):
            self.assertIn(marker, self.html)

    def test_ats_intelligence_v2_hides_retired_analysis_and_explains_scope(self):
        for marker in (
            "a.schema_version!==2",
            "This analysis used the retired keyword extractor and is hidden.",
            "Real skills across your target roles",
            "company products, navigation, legal copy, and contextual nouns are excluded",
            "source_section",
            "skill_type",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.html)


if __name__ == "__main__":
    unittest.main()
