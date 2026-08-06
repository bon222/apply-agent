"""Regression tests owned by the profile server environment."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from types import SimpleNamespace
from unittest.mock import AsyncMock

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

    def test_semantic_soft_skill_classifier_accepts_clear_behavioral_match(self):
        soft_count = len(profile_server._SOFT_SKILL_EXAMPLES)
        references = [(0.0, 1.0)] * (soft_count + 2)
        references[0] = (1.0, 0.0)
        self.assertEqual(
            "teamwork",
            profile_server._semantic_soft_skill([1.0, 0.0], tuple(references)),
        )

    def test_semantic_soft_skill_classifier_rejects_technical_match(self):
        soft_count = len(profile_server._SOFT_SKILL_EXAMPLES)
        references = [(0.7, 0.7)] * soft_count + [(1.0, 0.0), (1.0, 0.0)]
        self.assertIsNone(
            profile_server._semantic_soft_skill([1.0, 0.0], tuple(references)),
        )

    def test_paraphrased_soft_skill_moves_out_of_hard_skill_bucket(self):
        parsed = profile_server._parse_job(
            "- Works well with others in a fast-moving environment")
        soft_count = len(profile_server._SOFT_SKILL_EXAMPLES)
        references = [(0.0, 1.0)] * (soft_count + 2)
        references[0] = (1.0, 0.0)
        with (
            patch.object(kb, "embed_texts", return_value=[[1.0, 0.0]]),
            patch.object(
                profile_server,
                "_skill_classification_references",
                return_value=tuple(references),
            ),
        ):
            profile_server._promote_semantic_soft_skills(parsed)
        self.assertEqual([], parsed["hard_skills"])
        self.assertEqual([("teamwork", "required")], parsed["soft_skills"])

    def test_structured_v2_requirements_replace_the_broad_bullet_parser(self):
        parsed = profile_server._parse_job(
            "- [AirPods](https://apple.example/airpods)\n- Experience with Java")
        used = profile_server._apply_structured_requirements(parsed, [{
            "canonical_skill": "Java", "importance": "required",
            "category": "technical", "skill_type": "tool",
        }])
        self.assertTrue(used)
        self.assertEqual([("Java", "required")], parsed["hard_skills"])
        self.assertEqual([], parsed["soft_skills"])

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

    def test_profile_replace_rolls_back_files_when_collection_swap_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_profile_path, old_version_path = kb.PROFILE_PATH, kb.VERSION_PATH
            try:
                kb.PROFILE_PATH = str(Path(tmp) / "profile.json")
                kb.VERSION_PATH = str(Path(tmp) / "version.json")
                old_profile = {"personal": {"name": "Before"}}
                Path(kb.PROFILE_PATH).write_text(
                    '{"personal": {"name": "Before"}}', encoding="utf-8")
                Path(kb.VERSION_PATH).write_text('{"version": 4}', encoding="utf-8")
                fake_client, fake_staging = Mock(), Mock()
                with (
                    patch.object(
                        kb, "_stage_collection",
                        return_value=(fake_client, fake_staging, "staging", 2),
                    ),
                    patch.object(kb, "_activate_staging", side_effect=RuntimeError("swap")),
                    patch.object(kb, "_discard_staging"),
                ):
                    with self.assertRaisesRegex(RuntimeError, "swap"):
                        kb.replace_profile({"personal": {"name": "After"}})
                self.assertEqual(old_profile, kb.load_profile())
                self.assertEqual(4, kb.get_version())
            finally:
                kb.PROFILE_PATH, kb.VERSION_PATH = old_profile_path, old_version_path

    def test_profile_replace_rolls_back_first_file_when_second_commit_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_profile_path, old_version_path = kb.PROFILE_PATH, kb.VERSION_PATH
            try:
                kb.PROFILE_PATH = str(Path(tmp) / "profile.json")
                kb.VERSION_PATH = str(Path(tmp) / "version.json")
                Path(kb.PROFILE_PATH).write_text(
                    '{"personal": {"name": "Before"}}', encoding="utf-8")
                Path(kb.VERSION_PATH).write_text('{"version": 7}', encoding="utf-8")
                real_replace = kb.os.replace
                failed = False

                def fail_version_once(source, destination):
                    nonlocal failed
                    if destination == kb.VERSION_PATH and not failed:
                        failed = True
                        raise OSError("version disk failure")
                    return real_replace(source, destination)

                with (
                    patch.object(
                        kb, "_stage_collection",
                        return_value=(Mock(), Mock(), "staging", 2),
                    ),
                    patch.object(kb, "_discard_staging"),
                    patch.object(kb.os, "replace", side_effect=fail_version_once),
                ):
                    with self.assertRaisesRegex(OSError, "version disk failure"):
                        kb.replace_profile({"personal": {"name": "After"}})
                self.assertEqual("Before", kb.load_profile()["personal"]["name"])
                self.assertEqual(7, kb.get_version())
            finally:
                kb.PROFILE_PATH, kb.VERSION_PATH = old_profile_path, old_version_path

    def test_staging_add_failure_cleans_up_without_touching_active_collection(self):
        staging = Mock()
        staging.add.side_effect = RuntimeError("index failure")
        client = Mock()
        client.create_collection.return_value = staging
        with (
            patch.object(kb, "_embedding_fn", return_value=[[0.1, 0.2]]),
            patch.object(kb, "_chroma", return_value=client),
        ):
            with self.assertRaisesRegex(RuntimeError, "index failure"):
                kb._stage_collection({
                    "personal": {"name": "A", "email": "a@example.com"},
                }, "token")
        client.delete_collection.assert_called_once_with("profile-staging-token")
        client.get_collection.assert_not_called()


class SkillAssessmentTests(unittest.IsolatedAsyncioTestCase):
    def requirement(self, **overrides):
        value = {
            "canonical_skill": "Kubernetes", "canonical_key": "kubernetes",
            "raw_requirement": "Experience deploying services with Kubernetes",
            "importance": "required", "category": "technical", "skill_type": "tool",
            "source_section": "required", "frequency": 2,
            "extraction_confidence": 0.9,
        }
        value.update(overrides)
        return value

    async def assess(self, requirement, *, document="container deployment", similarity=0.5,
                     version=4):
        collection = Mock()
        collection.query.return_value = {
            "documents": [[document]] if document else [[]],
            "distances": [[1.0 - similarity]] if document else [[]],
        }
        ctx = SimpleNamespace(report_progress=AsyncMock())
        with (patch.object(profile_server, "_profile_collection", return_value=collection),
              patch.object(kb, "get_version", return_value=version)):
            return await profile_server.assess_skill_requirements([requirement], ctx)

    async def test_direct_lexical_support_is_strong(self):
        result = await self.assess(
            self.requirement(), document="Operated production Kubernetes clusters", similarity=0.4)
        self.assertEqual("strong", result["observations"][0]["evidence_state"])

    async def test_high_semantic_support_is_strong(self):
        result = await self.assess(self.requirement(canonical_skill="Cluster orchestration",
                                                   canonical_key="cluster orchestration",
                                                   skill_type="hard_skill"),
                                   similarity=0.74)
        self.assertEqual("strong", result["observations"][0]["evidence_state"])

    async def test_related_semantic_support_is_partial(self):
        result = await self.assess(self.requirement(skill_type="hard_skill"), similarity=0.63)
        self.assertEqual("partial", result["observations"][0]["evidence_state"])
        self.assertTrue(result["observations"][0]["evidence_excerpt"])

    async def test_related_technology_does_not_prove_a_named_tool(self):
        result = await self.assess(
            self.requirement(canonical_skill="Airflow", canonical_key="airflow"),
            document="Operated production Kubernetes clusters", similarity=0.78)
        self.assertEqual("not_evidenced", result["observations"][0]["evidence_state"])
        self.assertEqual("", result["observations"][0]["evidence_excerpt"])

    async def test_low_similarity_is_not_evidenced_without_claiming_absence(self):
        result = await self.assess(self.requirement(), similarity=0.2)
        observation = result["observations"][0]
        self.assertEqual("not_evidenced", observation["evidence_state"])
        self.assertIn("stored profile", observation["assessment_reason"])
        self.assertEqual("", observation["evidence_excerpt"])

    async def test_low_extraction_confidence_is_unknown(self):
        result = await self.assess(self.requirement(extraction_confidence=0.1))
        self.assertEqual("unknown", result["observations"][0]["evidence_state"])

    async def test_priority_category_and_profile_version_are_preserved(self):
        result = await self.assess(
            self.requirement(importance="preferred", category="behavioral",
                             skill_type="soft_skill"), version=7)
        observation = result["observations"][0]
        self.assertEqual("preferred", observation["importance"])
        self.assertEqual("behavioral", observation["category"])
        self.assertEqual("soft_skill", observation["skill_type"])
        self.assertEqual("required", observation["source_section"])
        self.assertEqual(2, observation["frequency"])
        self.assertEqual(7, result["profile_version"])

    async def test_unknown_enums_and_out_of_range_confidence_are_rejected(self):
        ctx = SimpleNamespace(report_progress=AsyncMock())
        with self.assertRaises(ValueError):
            await profile_server.assess_skill_requirements(
                [self.requirement(importance="mandatory")], ctx)
        with self.assertRaises(ValueError):
            await profile_server.assess_skill_requirements(
                [self.requirement(extraction_confidence=1.2)], ctx)

    async def test_maximum_requirement_count_is_enforced(self):
        ctx = SimpleNamespace(report_progress=AsyncMock())
        with self.assertRaisesRegex(ValueError, "at most 16"):
            await profile_server.assess_skill_requirements(
                [self.requirement(canonical_key=f"skill-{i}") for i in range(17)], ctx)

    def test_assessment_uses_serialized_profile_access_decorator(self):
        self.assertTrue(hasattr(profile_server.assess_skill_requirements, "__wrapped__"))


if __name__ == "__main__":
    unittest.main()
