"""Tests for deterministic document generation.

The whole point of the documents package is that output does not vary, so these
tests assert on the layout contract directly — margins, tab stop position,
section-header borders, font — rather than on a rendered blob. If a change moves
the right tab stop or drops the bottom border, the résumé silently stops looking
like the reference templates, and that is exactly what these catch.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

CLIENT = Path(__file__).resolve().parents[1] / "applyagent-client"
sys.path.insert(0, str(CLIENT))

from app import documents as dg  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402


def spec_dict(**overrides) -> dict:
    base = {
        "resume": {
            "document_type": "resume",
            "name": "Alex Chen",
            "contact_lines": ["San Francisco, CA",
                              "(415) 555-0142 | alex.chen.ds@gmail.com"],
            "sections": [
                {"name": "RELEVANT EXPERIENCE", "kind": "experience", "entries": [
                    {"org": "Stripe", "right": "San Francisco, CA", "roles": [
                        {"title": "Data Scientist", "dates": "Aug 2024 – Present",
                         "bullets": [{"text": "Design fraud models in Python, "
                                              "reducing false positives by 23%",
                                      "source_id": "exp.0.b1"}]}]}]},
                {"name": "SKILLS", "kind": "labeled",
                 "lines": ["**Technical:** Python, SQL, PyTorch"]},
            ],
            "coverage_notes": [],
        },
        "cover_letter": {
            "format": "block",
            "sender_lines": ["San Francisco, CA"],
            "date": "July 28, 2026",
            "recipient_lines": ["Hiring Manager", "Anthropic"],
            "salutation": "Dear Hiring Manager,",
            "paragraphs": [
                "I am applying for the Machine Learning Engineer role posted on your "
                "careers page, where the emphasis on production model reliability "
                "matches what I have spent the last two years doing at Stripe.",
                "At Stripe I designed the gradient-boosting ensemble now scoring "
                "card-present traffic, which cut false positives materially without "
                "loosening the fraud caught, under a hard latency budget.",
                "I would welcome the chance to discuss the role and can be reached at "
                "the address above at any time.",
            ],
            "closing": "Sincerely,",
            "signature": "Alex Chen",
        },
    }
    base.update(overrides)
    return base


PROFILE = {
    "personal": {"name": "Alex Chen", "email": "alex.chen.ds@gmail.com",
                 "location": "San Francisco, CA"},
    "experience": [{
        "title": "Data Scientist", "company": "Stripe", "location": "San Francisco, CA",
        "start": "Aug 2024", "end": "Present",
        "bullets": ["Builds fraud models",
                    "Reduced false positive rate by 23% on the consumer portfolio"],
    }],
}


class SchemaTests(unittest.TestCase):
    def test_parses_a_plain_json_object(self):
        app = dg.parse_application(json.dumps(spec_dict()))
        self.assertEqual("Alex Chen", app.resume.name)
        self.assertEqual(2, len(app.resume.sections))

    def test_parses_json_wrapped_in_a_code_fence(self):
        raw = "Here you go:\n```json\n" + json.dumps(spec_dict()) + "\n```\nHope that helps!"
        self.assertEqual("Alex Chen", dg.parse_application(raw).resume.name)

    def test_parses_json_followed_by_commentary(self):
        raw = json.dumps(spec_dict()) + "\n\nLet me know if you want changes."
        self.assertEqual("Alex Chen", dg.parse_application(raw).resume.name)

    def test_rejects_an_unknown_section_kind(self):
        bad = spec_dict()
        bad["resume"]["sections"][0]["kind"] = "timeline"
        with self.assertRaisesRegex(ValueError, "unknown section kind"):
            dg.parse_application(json.dumps(bad))

    def test_rejects_a_spec_with_no_name(self):
        bad = spec_dict()
        bad["resume"]["name"] = ""
        with self.assertRaisesRegex(ValueError, "missing the candidate name"):
            dg.parse_application(json.dumps(bad))

    def test_rejects_markdown_instead_of_json(self):
        with self.assertRaises(ValueError):
            dg.parse_application("# ALEX CHEN\n\n## EXPERIENCE\n- did things")


class DocxLayoutTests(unittest.TestCase):
    """The layout contract recovered from the reference .docx templates."""

    def setUp(self):
        self.style = dg.get_style("modern")
        self.spec = dg.parse_application(json.dumps(spec_dict())).resume
        self.doc = dg.build_resume_document(self.spec, self.style)

    def test_page_geometry_matches_the_templates(self):
        section = self.doc.sections[0]
        for margin in (section.left_margin, section.right_margin,
                       section.top_margin, section.bottom_margin):
            self.assertAlmostEqual(0.5, margin.inches, places=3)
        self.assertAlmostEqual(8.5, section.page_width.inches, places=2)
        self.assertAlmostEqual(11.0, section.page_height.inches, places=2)

    def test_right_tab_stop_equals_the_usable_width(self):
        """The single mechanism behind every aligned location and date column."""
        self.assertAlmostEqual(7.5, self.style.usable_width, places=3)
        stops = [
            stop.position.inches
            for p in self.doc.paragraphs
            for stop in p.paragraph_format.tab_stops
        ]
        self.assertTrue(stops, "no tab stops were emitted")
        for position in stops:
            self.assertAlmostEqual(7.5, position, places=3)

    def test_section_headers_carry_a_real_bottom_border(self):
        headers = [p for p in self.doc.paragraphs
                   if p.text.strip() in ("RELEVANT EXPERIENCE", "SKILLS")]
        self.assertEqual(2, len(headers))
        for header in headers:
            borders = header._element.get_or_add_pPr().find(qn("w:pBdr"))
            self.assertIsNotNone(borders, "section header has no paragraph border")
            self.assertIsNotNone(borders.find(qn("w:bottom")))

    def test_name_is_centered_bold_and_sized_from_the_style(self):
        header = self.doc.paragraphs[0]
        self.assertEqual("ALEX CHEN", header.text)
        self.assertEqual(1, header.alignment)
        run = header.runs[0]
        self.assertTrue(run.bold)
        self.assertAlmostEqual(16.0, run.font.size.pt, places=1)

    def test_every_run_uses_the_configured_font(self):
        for paragraph in self.doc.paragraphs:
            for run in paragraph.runs:
                self.assertEqual("Calibri", run.font.name)

    def test_organization_is_bold_and_role_is_italic(self):
        org = next(p for p in self.doc.paragraphs if p.text.startswith("Stripe"))
        self.assertTrue(org.runs[0].bold)
        role = next(p for p in self.doc.paragraphs if p.text.startswith("Data Scientist"))
        self.assertTrue(role.runs[0].italic)

    def test_inline_markup_becomes_real_bold_runs(self):
        skills = next(p for p in self.doc.paragraphs if "Python, SQL" in p.text)
        self.assertNotIn("**", skills.text)
        self.assertTrue(any(r.bold and "Technical" in r.text for r in skills.runs))

    def test_yu_preset_changes_only_what_the_sources_disagreed_on(self):
        yu = dg.get_style("yu_careerlink")
        self.assertAlmostEqual(20.0, yu.name_pt, places=1)
        self.assertTrue(yu.include_street_address)
        self.assertAlmostEqual(self.style.body_pt, yu.body_pt, places=1)
        self.assertAlmostEqual(self.style.usable_width, yu.usable_width, places=3)

    def test_renders_to_nonempty_docx_bytes(self):
        payload = dg.render_resume_docx(self.spec, self.style)
        self.assertGreater(len(payload), 5000)
        self.assertEqual(b"PK", payload[:2])  # a .docx is a zip archive

    def test_filename_follows_the_required_convention(self):
        self.assertEqual("ALEX CHEN RESUME.docx",
                         dg.document_filename("Alex Chen", "RESUME"))


class HtmlPreviewTests(unittest.TestCase):
    """The on-screen preview must show the same geometry as the .docx.

    It previously went through Markdown, which discards the right-aligned
    location/date columns and the ruled headers — so what was reviewed never
    resembled the file the employer received.
    """

    def setUp(self):
        self.style = dg.get_style("modern")
        self.spec = dg.parse_application(json.dumps(spec_dict())).resume
        self.html = dg.resume_to_html(self.spec, self.style)

    def test_left_right_rows_carry_both_halves(self):
        self.assertIn('class="left"', self.html)
        self.assertIn('class="right"', self.html)
        self.assertIn("San Francisco, CA", self.html)

    def test_section_headers_are_ruled_like_the_docx(self):
        self.assertIn("section-head", self.html)
        css = dg.document_css(self.style)
        self.assertIn("border-bottom", css)

    def test_css_is_derived_from_the_stylespec_so_it_cannot_drift(self):
        css = dg.document_css(self.style)
        self.assertIn(f"font-size: {self.style.body_pt}pt", css)
        self.assertIn(f"{self.style.name_pt}pt", css)
        self.assertIn(f"padding: {self.style.margin}in", css)
        self.assertIn(f"width: {self.style.page_width}in", css)

    def test_inline_markup_becomes_tags_and_content_is_escaped(self):
        raw = spec_dict()
        raw["resume"]["sections"][1]["lines"] = [
            "**Tech:** <script>alert(1)</script> & Python"]
        spec = dg.parse_application(json.dumps(raw)).resume
        html = dg.resume_to_html(spec, self.style)
        self.assertIn("<strong>Tech:</strong>", html)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("&amp;", html)

    def test_cover_letter_renders_its_block_parts(self):
        letter = dg.parse_application(json.dumps(spec_dict())).cover_letter
        html = dg.cover_letter_to_html(letter, self.style)
        self.assertIn("Dear Hiring Manager", html)
        self.assertIn("Sincerely", html)
        self.assertIn("<p>", html)

    def test_print_css_drops_the_screen_shadow(self):
        self.assertIn("box-shadow", dg.document_css(self.style, screen=True))
        self.assertNotIn("box-shadow:0", dg.document_css(self.style, screen=False))


class ValidatorTests(unittest.TestCase):
    def findings(self, bullet_text, *, dates="Jan 2022 – Jun 2023", profile=PROFILE):
        raw = spec_dict()
        role = raw["resume"]["sections"][0]["entries"][0]["roles"][0]
        role["bullets"] = [{"text": bullet_text, "source_id": "exp.0.b1"}]
        role["dates"] = dates
        app = dg.parse_application(json.dumps(raw))
        return dg.validate(app, profile, dg.get_style())

    def rules(self, bullet_text, **kw):
        return {f.rule for f in self.findings(bullet_text, **kw) if f.severity == "error"}

    def test_flags_a_terminal_period(self):
        self.assertIn("bullet_period", self.rules("Reduced false positives by 23%."))

    def test_flags_a_personal_pronoun(self):
        self.assertIn("pronoun", self.rules("Reduced my team's false positives by 23%"))

    def test_flags_a_banned_opener(self):
        self.assertIn("banned_opener", self.rules("Assisted with fraud model tuning"))

    def test_accepts_present_tense_in_a_current_role(self):
        rules = self.rules("Reduce false positives by 23%", dates="Aug 2024 – Present")
        self.assertNotIn("tense", rules)

    def test_accepts_past_tense_for_a_completed_achievement_in_a_current_role(self):
        """Standard practice: present for ongoing duties, past for a finished
        accomplishment within the same ongoing role. Demanding present tense
        throughout forced wrong grammar on real output."""
        rules = self.rules("Reduced false positives by 23%", dates="Aug 2024 – Present")
        self.assertNotIn("tense", rules)

    def test_flags_present_tense_in_a_finished_role(self):
        """The one direction that is always wrong — you cannot presently do a job
        you have left."""
        rules = self.rules("Reduce false positives by 23%", dates="Jan 2020 – Dec 2022")
        self.assertIn("tense", rules)

    def test_accepts_past_tense_in_a_finished_role(self):
        rules = self.rules("Reduced false positives by 23%", dates="Jan 2020 – Dec 2022")
        self.assertNotIn("tense", rules)

    def test_irregular_past_forms_are_recognised_as_past(self):
        """Adding a verb to the bank without teaching the tense check its
        irregular past form makes it *worse* than being absent: "Rebuilt" became
        a known verb that read as present tense, inventing a tense error."""
        for verb in ("Rebuilt", "Rewrote", "Built", "Led", "Taught", "Oversaw"):
            rules = self.rules(f"{verb} the quarterly reporting workflow",
                               dates="Jan 2020 – Dec 2022")
            self.assertNotIn("tense", rules, f"{verb} wrongly flagged as present")
            self.assertNotIn("verb_bank", rules, f"{verb} missing from the bank")

    def test_ed_verbs_that_also_read_as_adjectives_count_as_past_tense(self):
        """"Automated a manual audit" was reported as present tense because
        "automated" had been listed as an adjective. Opening a bullet, every one
        of these is the verb."""
        for verb in ("Automated", "Advanced", "Distributed", "Integrated",
                     "Combined", "Detailed"):
            rules = self.rules(f"{verb} the quarterly reporting workflow",
                               dates="Jan 2020 – Dec 2022")
            self.assertNotIn("tense", rules, f"{verb} wrongly flagged")

    def test_flags_a_metric_absent_from_the_profile(self):
        """The core anti-fabrication check."""
        self.assertIn("unsupported_metric", self.rules("Reduced false positives by 87%"))

    def test_accepts_a_metric_present_in_the_source_bullet(self):
        self.assertNotIn("unsupported_metric", self.rules("Reduced false positives by 23%"))

    def test_flags_an_unknown_source_id(self):
        raw = spec_dict()
        raw["resume"]["sections"][0]["entries"][0]["roles"][0]["bullets"] = [
            {"text": "Reduced false positives by 23%", "source_id": "exp.9.b9"}]
        app = dg.parse_application(json.dumps(raw))
        rules = {f.rule for f in dg.validate(app, PROFILE, dg.get_style())}
        self.assertIn("unknown_source", rules)

    def test_flags_english_listed_as_a_language(self):
        raw = spec_dict()
        raw["resume"]["sections"][1]["lines"] = ["Languages: English, Mandarin (Fluent)"]
        app = dg.parse_application(json.dumps(raw))
        rules = {f.rule for f in dg.validate(app, PROFILE, dg.get_style())}
        self.assertIn("english_language", rules)

    def test_flags_references_available_on_request(self):
        raw = spec_dict()
        raw["resume"]["sections"][1]["lines"] = ["References available upon request"]
        app = dg.parse_application(json.dumps(raw))
        rules = {f.rule for f in dg.validate(app, PROFILE, dg.get_style())}
        self.assertIn("references", rules)

    def test_flags_a_cover_letter_with_too_few_paragraphs(self):
        raw = spec_dict()
        raw["cover_letter"]["paragraphs"] = ["Only one paragraph here, which is short."]
        app = dg.parse_application(json.dumps(raw))
        rules = {f.rule for f in dg.validate(app, PROFILE, dg.get_style())}
        self.assertIn("cl_paragraphs", rules)

    def test_flags_an_unsupported_general_claim_in_the_letter(self):
        raw = spec_dict()
        raw["cover_letter"]["paragraphs"][1] += " I have good communication skills."
        app = dg.parse_application(json.dumps(raw))
        rules = {f.rule for f in dg.validate(app, PROFILE, dg.get_style())}
        self.assertIn("cl_generic_claim", rules)

    def test_a_clean_spec_produces_no_blocking_errors(self):
        app = dg.parse_application(json.dumps(spec_dict()))
        errors = dg.errors(dg.validate(app, PROFILE, dg.get_style()))
        self.assertEqual([], [f.rule for f in errors])


class LiveRunRegressionTests(unittest.TestCase):
    """Defects found by running real profiles through the real model.

    Each of these shipped a visibly broken or dishonest document before it was
    caught, so each gets a test.
    """

    def test_an_empty_section_is_dropped_not_rendered_as_a_bare_header(self):
        raw = spec_dict()
        raw["resume"]["sections"].append(
            {"name": "ADDITIONAL INFORMATION", "kind": "labeled", "lines": []})
        spec = dg.parse_application(json.dumps(raw)).resume
        self.assertNotIn("ADDITIONAL INFORMATION", [s.name for s in spec.sections])
        self.assertNotIn("ADDITIONAL INFORMATION", dg.resume_to_markdown(spec))

    def test_an_entry_with_no_content_is_dropped(self):
        raw = spec_dict()
        raw["resume"]["sections"][0]["entries"].append({"org": "", "right": ""})
        spec = dg.parse_application(json.dumps(raw)).resume
        self.assertEqual(1, len(spec.sections[0].entries))

    def test_the_cover_letter_date_is_set_by_the_system_not_the_model(self):
        import datetime
        raw = spec_dict()
        raw["cover_letter"]["date"] = "October 24, 2025"   # what a live run produced
        bundle = dg.assemble(json.dumps(raw), profile=PROFILE, style=dg.get_style(),
                             today=datetime.date(2026, 7, 28))
        self.assertEqual("July 28, 2026", bundle["spec"]["cover_letter"]["date"])
        self.assertIn("July 28, 2026", bundle["cover_letter"])

    def test_an_invented_location_is_blocked(self):
        """A live run wrote "West Lafayette, IN" for a university whose location
        the profile never stated. True in the world, absent from the evidence."""
        raw = spec_dict()
        raw["resume"]["sections"][0]["entries"][0]["right"] = "West Lafayette, IN"
        app = dg.parse_application(json.dumps(raw))
        errors = {f.rule for f in dg.errors(dg.validate(app, PROFILE, dg.get_style()))}
        self.assertIn("invented_entry_fact", errors)

    def test_a_location_present_in_the_profile_is_accepted(self):
        app = dg.parse_application(json.dumps(spec_dict()))
        rules = {f.rule for f in dg.validate(app, PROFILE, dg.get_style())}
        self.assertNotIn("invented_entry_fact", rules)

    def test_a_figure_merged_from_a_sibling_bullet_is_not_a_false_positive(self):
        """Résumés legitimately merge two source bullets; scoping the metric
        check to one bullet flagged honest work."""
        profile = {
            "personal": {"name": "A", "email": "a@b.co", "location": "Chicago, IL"},
            "experience": [{
                "title": "Manager", "company": "Grove", "location": "Chicago, IL",
                "start": "Jun 2016", "end": "Feb 2020",
                "bullets": ["Managed inbound logistics for 480 retail locations",
                            "Built a demand model that reduced stockouts by 27%"],
            }],
        }
        raw = spec_dict()
        entry = raw["resume"]["sections"][0]["entries"][0]
        entry["org"], entry["right"] = "Grove", "Chicago, IL"
        entry["roles"][0] = {
            "title": "Manager", "dates": "Jun 2016 – Feb 2020",
            "bullets": [{"text": "Built a demand model that reduced stockouts by 27% "
                                 "across 480 retail locations",
                         "source_id": "exp.0.b1"}]}
        app = dg.parse_application(json.dumps(raw))
        rules = [f.rule for f in dg.validate(app, profile, dg.get_style())]
        self.assertNotIn("unsupported_metric", rules)

    def test_tense_invariant_verbs_are_not_flagged_in_either_direction(self):
        for dates in ("Aug 2024 – Present", "Jan 2020 – Dec 2022"):
            raw = spec_dict()
            role = raw["resume"]["sections"][0]["entries"][0]["roles"][0]
            role["dates"] = dates
            role["bullets"] = [{"text": "Cut reporting turnaround for the operations team",
                                "source_id": "exp.0.b1"}]
            app = dg.parse_application(json.dumps(raw))
            rules = {f.rule for f in dg.validate(app, PROFILE, dg.get_style())}
            self.assertNotIn("tense", rules, f"'Cut' wrongly flagged for {dates}")
            self.assertNotIn("verb_bank", rules)

    def test_third_person_verbs_are_corrected_not_mistaken_for_unknown_words(self):
        """A live run wrote "Directs", "Cuts", "Negotiates" throughout. Those are
        the wrong résumé voice, and they were also wrongly reported as unknown
        verbs — two bad signals from one cause."""
        raw = spec_dict()
        role = raw["resume"]["sections"][0]["entries"][0]["roles"][0]
        role["dates"] = "Aug 2024 – Present"
        role["bullets"] = [{"text": "Directs a 34-person team across four sites",
                            "source_id": "exp.0.b1"}]
        app = dg.parse_application(json.dumps(raw))
        findings = dg.validate(app, PROFILE, dg.get_style())
        rules = {f.rule for f in findings}
        self.assertIn("verb_voice", rules)
        self.assertNotIn("verb_bank", rules)
        self.assertIn("Direct", next(f.message for f in findings
                                     if f.rule == "verb_voice"))

    def test_the_bare_verb_form_is_accepted(self):
        raw = spec_dict()
        role = raw["resume"]["sections"][0]["entries"][0]["roles"][0]
        role["dates"] = "Aug 2024 – Present"
        role["bullets"] = [{"text": "Direct a 34-person team across four sites",
                            "source_id": "exp.0.b1"}]
        app = dg.parse_application(json.dumps(raw))
        rules = {f.rule for f in dg.validate(app, PROFILE, dg.get_style())}
        self.assertNotIn("verb_voice", rules)
        self.assertNotIn("verb_bank", rules)

    def test_flat_profile_sections_are_addressable(self):
        """PUBLICATIONS entries had nothing citable to point at, so a live run
        invented "pub.0" — which is now the real id."""
        profile = dict(PROFILE)
        profile["publications"] = ['Vasquez, E. "A Paper." ACL (2024): 1-10.']
        profile["awards"] = [{"name": "Best Paper", "organization": "ACL", "date": "2024"}]
        ids = dict(dg.iter_profile_bullets(profile))
        self.assertIn("pub.0", ids)
        self.assertIn("awd.0", ids)
        text = dg.render_profile_evidence(profile)
        self.assertIn("[pub.0]", text)
        self.assertIn("[awd.0]", text)

    def test_citations_are_not_graded_as_accomplishment_bullets(self):
        raw = spec_dict()
        raw["resume"]["sections"].append({
            "name": "PUBLICATIONS", "kind": "oneline",
            "entries": [{"org": 'Vasquez, E. "A Paper." ACL (2024): 1-10.',
                         "right": "2024"}]})
        app = dg.parse_application(json.dumps(raw))
        located = [f for f in dg.validate(app, PROFILE, dg.get_style())
                   if "PUBLICATIONS" in f.location]
        self.assertEqual([], [f.rule for f in located if f.rule in
                              ("bullet_rung", "verb_bank", "tense", "verb_start")])

    def test_a_thin_profile_is_reported_as_the_cause_not_blamed_on_the_draft(self):
        """A candidate with one job and two bullets cannot be written into a
        strong résumé. The system should say so rather than fail them silently."""
        thin = {"personal": {"name": "Tom Byrne", "email": "t@b.co",
                             "location": "Cleveland, OH"},
                "experience": [{"title": "Sales Associate", "company": "Northside",
                                "location": "Cleveland, OH",
                                "bullets": ["Helps customers find products"]}]}
        bundle = dg.assemble(json.dumps(spec_dict()), profile=thin, style=dg.get_style())
        self.assertTrue(bundle["thin_profile"])
        message = next(f["message"] for f in bundle["findings"]
                       if f["rule"] == "thin_profile")
        self.assertIn("Add accomplishments", message)

    def test_a_full_profile_is_not_reported_as_thin(self):
        full = {"personal": {"name": "A", "email": "a@b.co"},
                "experience": [{"title": "T", "company": "C",
                                "bullets": [f"Did thing {i}" for i in range(12)]}]}
        bundle = dg.assemble(json.dumps(spec_dict()), profile=full, style=dg.get_style())
        self.assertFalse(bundle["thin_profile"])

    def test_a_cv_is_not_held_to_the_one_page_resume_budget(self):
        """The source guide states a CV's length is flexible, explicitly unlike a
        résumé — holding one to a page was deleting publications."""
        raw = spec_dict()
        raw["resume"]["document_type"] = "cv"
        entry = raw["resume"]["sections"][0]["entries"][0]
        entry["roles"][0]["bullets"] = [
            {"text": f"Researched topic {i} across the department archive",
             "source_id": "exp.0.b1"} for i in range(80)]
        app = dg.parse_application(json.dumps(raw))
        rules = {f.rule for f in dg.validate(app, PROFILE, dg.get_style())}
        self.assertNotIn("page_budget", rules)

    def test_a_resume_is_still_held_to_the_page_budget(self):
        raw = spec_dict()
        entry = raw["resume"]["sections"][0]["entries"][0]
        entry["roles"][0]["bullets"] = [
            {"text": f"Researched topic {i} across the department archive",
             "source_id": "exp.0.b1"} for i in range(80)]
        app = dg.parse_application(json.dumps(raw))
        rules = {f.rule for f in dg.validate(app, PROFILE, dg.get_style())}
        self.assertIn("page_budget", rules)

    def test_present_tense_lead_is_not_flagged_as_a_spelling_error(self):
        """The tense rule demands "Lead" for a current role; the spelling rule
        used to call that a typo."""
        raw = spec_dict()
        role = raw["resume"]["sections"][0]["entries"][0]["roles"][0]
        role["dates"] = "Aug 2024 – Present"
        role["bullets"] = [{"text": "Lead a 3-person research project on retrieval",
                            "source_id": "exp.0.b1"}]
        app = dg.parse_application(json.dumps(raw))
        rules = {f.rule for f in dg.validate(app, PROFILE, dg.get_style())}
        self.assertNotIn("spelling", rules)
        self.assertNotIn("verb_bank", rules)
        self.assertNotIn("tense", rules)

    def test_an_unsupported_standalone_fact_is_removed_rather_than_blocking(self):
        """Across runs the model kept restoring a university's real city because
        it knows it independently of the profile. Deleting the field is
        unambiguous and strictly more truthful, so the document ships correct
        instead of being blocked forever."""
        raw = spec_dict()
        raw["resume"]["sections"][0]["entries"][0]["right"] = "West Lafayette, IN"
        bundle = dg.assemble(json.dumps(raw), profile=PROFILE, style=dg.get_style())

        self.assertNotIn("West Lafayette", bundle["resume"])
        self.assertEqual(0, bundle["blocking_count"])
        note = next(f for f in bundle["findings"]
                    if f["rule"] == "removed_invented_fact")
        self.assertIn("West Lafayette, IN", note["message"])
        self.assertIn("Add it to the profile", note["message"])

    def test_removal_never_touches_bullets_or_metrics(self):
        """Only standalone fields are auto-edited; a fabricated metric is a
        judgement call and must still gate."""
        raw = spec_dict()
        raw["resume"]["sections"][0]["entries"][0]["roles"][0]["bullets"] = [
            {"text": "Reduced false positives by 87%", "source_id": "exp.0.b1"}]
        bundle = dg.assemble(json.dumps(raw), profile=PROFILE, style=dg.get_style())
        self.assertIn("87%", bundle["resume"])
        self.assertGreater(bundle["blocking_count"], 0)

    def test_a_oneline_entry_is_never_gutted_by_removal(self):
        """For a citation the whole line IS the content — blanking it would
        destroy the entry, so those still gate instead."""
        raw = spec_dict()
        raw["resume"]["sections"].append({
            "name": "MEMBERSHIPS", "kind": "oneline",
            "entries": [{"org": "Institute of Unrelated Studies",
                         "right": "Reykjavik, Iceland"}]})
        bundle = dg.assemble(json.dumps(raw), profile=PROFILE, style=dg.get_style())
        self.assertIn("Reykjavik", bundle["resume"])
        self.assertTrue(any(f["rule"] == "invented_entry_fact"
                            for f in bundle["findings"]))

    def test_a_sub_threshold_gpa_is_withheld_from_the_model(self):
        """Live runs printed a 2.8 GPA repeatedly once the model had seen it.
        Withholding the number is more reliable than forbidding its use."""
        profile = {"personal": {"name": "A", "email": "a@b.co"},
                   "education": [{"institution": "Tri-C", "degree": "Associate of Arts",
                                  "grade": "GPA 2.8/4.0", "details": []}]}
        text = dg.render_profile_evidence(profile, gpa_floor=3.0)
        self.assertNotIn("2.8", text)
        self.assertIn("withheld", text)

    def test_a_qualifying_gpa_is_passed_through_with_its_honours(self):
        profile = {"personal": {"name": "A", "email": "a@b.co"},
                   "education": [{"institution": "BU", "degree": "BS",
                                  "grade": "GPA 3.64/4.0, Dean's List", "details": []}]}
        text = dg.render_profile_evidence(profile, gpa_floor=3.0)
        self.assertIn("3.64", text)
        self.assertIn("Dean's List", text)

    def test_citation_sections_imply_cv_length_whatever_the_label_says(self):
        """Live runs labelled an academic document "resume" while giving it
        PUBLICATIONS and PRESENTATIONS sections; the label was wrong far more
        often than the content was."""
        raw = spec_dict()
        raw["resume"]["document_type"] = "resume"
        raw["resume"]["sections"].append({
            "name": "PUBLICATIONS", "kind": "oneline",
            "entries": [{"org": 'Vasquez, E. "A Paper." ACL (2024).', "right": "2024"}]})
        entry = raw["resume"]["sections"][0]["entries"][0]
        entry["roles"][0]["bullets"] = [
            {"text": f"Researched topic {i} across the department archive",
             "source_id": "exp.0.b1"} for i in range(80)]
        app = dg.parse_application(json.dumps(raw))
        rules = {f.rule for f in dg.validate(app, PROFILE, dg.get_style())}
        self.assertNotIn("page_budget", rules)

    def test_magnitude_suffixes_are_not_mistaken_for_fabrication(self):
        """A live run wrote "$180,000" from a profile's "$180k" and was accused
        of inventing the figure. Same fact, two spellings."""
        profile = {
            "personal": {"name": "A", "email": "a@b.co", "location": "Durham, NC"},
            "experience": [{"title": "Fellow", "company": "Duke", "location": "Durham, NC",
                            "start": "Sep 2023", "end": "Present",
                            "bullets": ["Secured a $180k NSF supplement for two researchers"]}],
        }
        raw = spec_dict()
        entry = raw["resume"]["sections"][0]["entries"][0]
        entry["org"], entry["right"] = "Duke", "Durham, NC"
        entry["roles"][0] = {
            "title": "Fellow", "dates": "Sep 2023 – Present",
            "bullets": [{"text": "Secure $180,000 in NSF funding supporting two researchers",
                         "source_id": "exp.0.b0"}]}
        app = dg.parse_application(json.dumps(raw))
        rules = [f.rule for f in dg.validate(app, profile, dg.get_style())]
        self.assertNotIn("unsupported_metric", rules)

    def test_a_genuinely_invented_figure_is_still_caught(self):
        profile = {
            "personal": {"name": "A", "email": "a@b.co", "location": "Durham, NC"},
            "experience": [{"title": "Fellow", "company": "Duke", "location": "Durham, NC",
                            "start": "Sep 2023", "end": "Present",
                            "bullets": ["Secured a $180k NSF supplement"]}],
        }
        raw = spec_dict()
        entry = raw["resume"]["sections"][0]["entries"][0]
        entry["org"], entry["right"] = "Duke", "Durham, NC"
        entry["roles"][0] = {
            "title": "Fellow", "dates": "Sep 2023 – Present",
            "bullets": [{"text": "Secure $4,500,000 in NSF funding",
                         "source_id": "exp.0.b0"}]}
        app = dg.parse_application(json.dumps(raw))
        errors = {f.rule for f in dg.errors(dg.validate(app, profile, dg.get_style()))}
        self.assertIn("unsupported_metric", errors)

    def test_a_half_empty_page_is_reported_as_wasted_space(self):
        app = dg.parse_application(json.dumps(spec_dict()))
        rules = {f.rule for f in dg.validate(app, PROFILE, dg.get_style())}
        self.assertIn("page_underfill", rules)


class PageFitTests(unittest.TestCase):
    def test_a_short_resume_fits_one_page(self):
        spec = dg.parse_application(json.dumps(spec_dict())).resume
        self.assertTrue(dg.page_fit(spec, dg.get_style())["fits"])

    def test_an_overlong_resume_is_flagged_with_an_overflow_count(self):
        raw = spec_dict()
        entry = raw["resume"]["sections"][0]["entries"][0]
        entry["roles"][0]["bullets"] = [
            {"text": f"Delivered workstream {i} across the platform using Python "
                     f"and Spark, improving throughput for the wider team",
             "source_id": "exp.0.b1"} for i in range(80)]
        spec = dg.parse_application(json.dumps(raw)).resume
        fit = dg.page_fit(spec, dg.get_style())
        self.assertFalse(fit["fits"])
        self.assertGreater(fit["overflow_lines"], 0)

    def test_compaction_fits_the_page_and_preserves_ats_bearing_bullets(self):
        raw = spec_dict()
        entry = raw["resume"]["sections"][0]["entries"][0]
        entry["roles"][0]["bullets"] = [
            {"text": "Implemented Kubernetes deployment controls for Python services",
             "source_id": "exp.0.b1"},
            *[
                {"text": f"Documented internal workstream {i} for the wider team",
                 "source_id": "exp.0.b1"}
                for i in range(55)
            ],
        ]
        resume = dg.parse_application(json.dumps(raw)).resume
        requirements = [{
            "canonical_skill": "Kubernetes", "importance": "required",
            "category": "technical", "skill_type": "tool",
            "evidence_state": "partial",
        }]
        compacted, report = dg.compact_resume_to_fit(
            resume, dg.get_style(), job_text="Kubernetes is required",
            skill_requirements=requirements)
        text = dg.resume_to_text(compacted)
        self.assertTrue(report["applied"])
        self.assertTrue(report["fits"])
        self.assertGreater(report["removed_bullets"], 0)
        self.assertIn("Kubernetes", text)


class AtsTests(unittest.TestCase):
    POSTING = ("We need strong Python and SQL. Python is essential, and Python "
               "experience with Spark is required. Kubernetes is a plus. "
               "Bachelor's degree required.")

    def test_frequency_weighting_prefers_the_most_repeated_skill(self):
        keywords = dg.extract_keywords(self.POSTING, None, "Data Scientist")
        hard = keywords["hard_skills"]
        self.assertGreater(hard["python"], hard["kubernetes"])
        self.assertNotIn("r", hard)  # must not match the letter in "required"
        self.assertNotIn("go", hard)  # must not match inside another word

    def test_missing_skills_are_reported_most_frequent_first(self):
        result = dg.score_application(
            "Alex Chen\nEXPERIENCE\nBuilt reports in SQL", self.POSTING,
            None, "Data Scientist", 2.0)
        self.assertIn("python", result["missing_hard_skills"])
        self.assertLess(result["rate"], 100.0)

    def test_a_covering_resume_scores_above_a_thin_one(self):
        strong = dg.score_application(
            "Python, SQL, Spark, Kubernetes. Bachelor of Science. Data Scientist",
            self.POSTING, None, "Data Scientist", 2.0)
        weak = dg.score_application("Wrote documents", self.POSTING, None,
                                    "Data Scientist", 2.0)
        self.assertGreater(strong["rate"], weak["rate"])
        self.assertTrue(strong["meets_target"])

    def test_targets_follow_the_documented_thresholds(self):
        self.assertEqual(75.0, dg.target_for(1.0))
        self.assertEqual(80.0, dg.target_for(5.0))

    def test_structured_requirements_override_the_lexicon(self):
        requirements = [
            {"canonical_skill": "Terraform", "importance": "required",
             "category": "technical"},
            {"canonical_skill": "Collaboration", "importance": "preferred",
             "category": "behavioral"},
        ]
        keywords = dg.extract_keywords(self.POSTING, requirements, "Data Scientist")
        self.assertIn("Terraform", keywords["hard_skills"])
        self.assertNotIn("Collaboration", keywords["hard_skills"])
        self.assertIn("Collaboration", keywords["soft_skills"])
        self.assertEqual([], keywords["other"])

    def test_all_profile_supported_terms_clear_an_otherwise_impossible_gate(self):
        requirements = [
            {"canonical_skill": "Kubernetes", "importance": "required",
             "category": "technical", "skill_type": "tool",
             "evidence_state": "partial"},
            {"canonical_skill": "Airflow", "importance": "required",
             "category": "technical", "skill_type": "tool",
             "evidence_state": "not_evidenced"},
        ]
        result = dg.score_application(
            "Related container orchestration work using Kubernetes",
            "Kubernetes and Airflow are required", requirements,
            "Platform Engineer", 5.0)
        self.assertLess(result["rate"], result["target"])
        self.assertTrue(result["meets_target"])
        self.assertEqual("profile_supported_terms", result["gate_basis"])
        self.assertEqual(["Kubernetes"], result["supported"]["matched"])
        self.assertEqual([], result["supported"]["missing"])

    def test_missing_partial_evidence_term_remains_a_gate_failure(self):
        requirements = [{
            "canonical_skill": "Kubernetes", "importance": "required",
            "category": "technical", "skill_type": "tool",
            "evidence_state": "partial",
        }]
        result = dg.score_application(
            "Worked with container orchestration",
            "Kubernetes is required", requirements, "Platform Engineer", 5.0)
        self.assertFalse(result["meets_target"])
        self.assertEqual(["Kubernetes"], result["supported"]["missing"])

    def test_supported_term_must_be_in_resume_not_only_the_cover_letter(self):
        requirements = [{
            "canonical_skill": "Kubernetes", "importance": "required",
            "category": "technical", "skill_type": "tool",
            "evidence_state": "partial",
        }]
        result = dg.score_application(
            "Resume without the literal term.\nCover letter: Kubernetes",
            "Kubernetes is required", requirements, "Platform Engineer", 5.0,
            supported_document_text="Resume without the literal term.")
        self.assertFalse(result["supported"]["meets_target"])
        self.assertEqual(["Kubernetes"], result["supported"]["missing"])


class ProfileViewTests(unittest.TestCase):
    def test_every_bullet_is_labelled_with_a_resolvable_id(self):
        text = dg.render_profile_evidence(PROFILE)
        ids = dict(dg.iter_profile_bullets(PROFILE))
        self.assertEqual({"exp.0.b0", "exp.0.b1"}, set(ids))
        for bullet_id in ids:
            self.assertIn(f"[{bullet_id}]", text)

    def test_the_whole_profile_is_present_not_a_retrieved_subset(self):
        text = dg.render_profile_evidence(PROFILE)
        for bullet in PROFILE["experience"][0]["bullets"]:
            self.assertIn(bullet, text)

    def test_each_role_is_labelled_ended_or_current(self):
        """Whether a role has ended is computable, and inferring it from dates is
        a step models get wrong in both directions — a live run rewrote four
        past-tense profile bullets into present tense for a finished internship."""
        profile = {
            "personal": {"name": "A", "email": "a@b.co"},
            "experience": [
                {"title": "Intern", "company": "Acme", "start": "Jun 2025",
                 "end": "Aug 2025", "bullets": ["Produced reports"]},
                {"title": "Analyst", "company": "Beta", "start": "Sep 2025",
                 "end": "present", "bullets": ["Directs the team"]},
            ],
            "projects": [{"name": "Thing", "dates": "Feb 2025",
                          "bullets": ["Built it"]}],
        }
        text = dg.render_profile_evidence(profile)
        self.assertEqual(2, text.count("[ENDED"))     # finished job + project
        self.assertEqual(1, text.count("[CURRENT ROLE"))
        ended_block = text.split("[exp.0]")[1].split("[exp.1]")[0]
        self.assertIn("PAST tense", ended_block)

    def test_relevance_hints_are_additive_not_a_filter(self):
        text = dg.render_profile_evidence(PROFILE, ["Kubernetes"])
        self.assertIn("RELEVANCE HINTS", text)
        self.assertIn("Kubernetes", text)
        self.assertIn("Builds fraud models", text)


class AssembleTests(unittest.TestCase):
    def test_assemble_returns_documents_metrics_and_the_durable_spec(self):
        bundle = dg.assemble(
            json.dumps(spec_dict()), profile=PROFILE, style=dg.get_style(),
            job_text=AtsTests.POSTING, job_title="Data Scientist", years_experience=2.0)
        self.assertIn("# Alex Chen", bundle["resume"])
        self.assertIn("Dear Hiring Manager", bundle["cover_letter"])
        self.assertEqual(0, bundle["blocking_count"])
        self.assertIn("rate", bundle["ats"])
        self.assertTrue(bundle["page_fit"]["fits"])
        # The spec round-trips, which is what makes re-rendering free.
        dg.ResumeSpec.parse(bundle["spec"]["resume"])

    def test_rule_feedback_names_the_specific_missing_keywords(self):
        bundle = dg.assemble(
            json.dumps(spec_dict()), profile=PROFILE, style=dg.get_style(),
            job_text=AtsTests.POSTING, job_title="Data Scientist", years_experience=2.0)
        feedback = dg.rule_feedback(bundle)
        self.assertIn("ATS KEYWORD COVERAGE", feedback)
        self.assertIn("kubernetes", feedback.lower())

    def test_meets_bar_fails_on_a_blocking_violation(self):
        raw = spec_dict()
        raw["resume"]["sections"][0]["entries"][0]["roles"][0]["bullets"] = [
            {"text": "Reduced false positives by 87%.", "source_id": "exp.0.b1"}]
        bundle = dg.assemble(json.dumps(raw), profile=PROFILE, style=dg.get_style())
        self.assertGreater(bundle["blocking_count"], 0)
        self.assertFalse(dg.meets_bar(bundle, require_ats=False))


if __name__ == "__main__":
    unittest.main()
