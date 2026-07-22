"""Regression tests owned by the profile server environment."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server-profile"))

import kb  # noqa: E402
import profile_server  # noqa: E402


class ScoringTests(unittest.TestCase):
    def test_preferred_structured_requirements_do_not_become_required(self):
        parsed = profile_server._parse_job(
            "Preferred qualifications:\n- 10+ years of COBOL experience\n- Master's degree")
        self.assertIsNone(parsed["required_years"])
        self.assertEqual(10, parsed["preferred_years"])
        self.assertIsNone(parsed["required_degree"])
        self.assertEqual(4, parsed["preferred_degree"])

    def test_experience_gaps_are_not_counted(self):
        meta = kb.derive_meta({
            "personal": {"years_experience": None}, "education": [],
            "experience": [
                {"start": "2000", "end": "2002"},
                {"start": "2020", "end": "2022"},
            ],
        })
        self.assertEqual(4.0, meta["total_years_experience"])

    def test_overlapping_roles_are_not_double_counted(self):
        self.assertEqual(5.0, kb._years_span([
            {"start": "2020", "end": "2024"},
            {"start": "2022", "end": "2025"},
        ]))

    def test_corrupt_profile_is_not_silently_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = kb.PROFILE_PATH
            try:
                kb.PROFILE_PATH = str(Path(tmp) / "profile.json")
                Path(kb.PROFILE_PATH).write_text("{broken", encoding="utf-8")
                with self.assertRaises(RuntimeError):
                    kb.load_profile()
            finally:
                kb.PROFILE_PATH = old


if __name__ == "__main__":
    unittest.main()
