from contextlib import redirect_stdout
import importlib.util
from io import StringIO
import json
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch


MODULE_SPEC = importlib.util.spec_from_file_location(
    "skills_verify", Path(__file__).resolve().parents[2] / "verify.py"
)
if MODULE_SPEC is None or MODULE_SPEC.loader is None:
    raise RuntimeError("Cannot load the repository verifier")
verify = importlib.util.module_from_spec(MODULE_SPEC)
MODULE_SPEC.loader.exec_module(verify)

BLOCKING_CHECKS = (
    "check_required_files",
    "check_log_format",
    "check_legacy_trail_append_only",
    "check_no_mojibake",
    "check_required_markdown_docs",
    "check_stale_path_tokens",
    "check_memory_rules_one_copy",
    "check_session_files",
    "check_transcript_references",
    "check_session_fidelity_structure",
    "check_trigger_evaluation",
    "check_unfilled_placeholders",
    "check_derived_artifact_freshness",
    "check_citation_version",
    "check_learning_source_freshness",
    "check_iteration_claim_integrity",
)


def synthetic_trail(body: str, slug: str | None = None, present: bool = True):
    text = (
        f"## 2026-09-05 - {slug or verify.REVERSAL_HONESTY_CONTRACT_SLUG}\n\n"
        f"{body}\n"
    )
    return patch.multiple(
        verify,
        SCOPE=Path("scope"),
        _trail_files=Mock(return_value=[Path("scope/audit-trail.md")] if present else []),
        _trail_text=Mock(return_value=text),
    )


class ReversalReviewTests(unittest.TestCase):
    def test_unmarked_cues_remain_visible_for_review(self):
        for body in (
            "No file or commit was reverted.",
            "The file was reverted after the test failed.",
            'An example of a reversal is "I reverted the change".',
        ):
            with self.subTest(body=body), synthetic_trail(body):
                warnings = verify.check_reversal_honesty_gate()
                self.assertEqual(len(warnings), 1)
                self.assertIn("reverted", warnings[0])

    def test_marked_reversal_needs_no_warning(self):
        with synthetic_trail("[!REVERSAL] The file was reverted."):
            self.assertEqual(verify.check_reversal_honesty_gate(), [])

    def test_cueless_text_is_not_claimed_as_semantically_verified(self):
        body = "Initially chose X; later chose Y instead after the check failed."
        with synthetic_trail(body):
            self.assertEqual(verify.check_reversal_honesty_gate(), [])

    def test_pre_contract_entry_is_not_flagged(self):
        with synthetic_trail("The file was reverted.", "older-entry"):
            self.assertEqual(verify.check_reversal_honesty_gate(), [])

    def test_missing_log_is_left_to_blocking_checks(self):
        with synthetic_trail("The file was reverted.", present=False):
            self.assertEqual(verify.check_reversal_honesty_gate(), [])


class UnfilledPlaceholderTests(unittest.TestCase):
    def test_stub_residue_fails(self):
        for body in (
            "**Across-trail macro-Hansei**:\n\nTODO",
            "- outcome: TODO",
            "[!DECISION] TODO",
            "1. TODO",
            "TODO — state a falsifiable prediction.",
            "TODO (provider, tool-call ID prefix)",
            "TODO or N/A",
        ):
            with self.subTest(body=body), synthetic_trail(body, "new-entry"):
                failures = verify.check_unfilled_placeholders()
                self.assertEqual(len(failures), 1)
                self.assertIn("new-entry", failures[0])

    def test_prose_mentioning_todo_passes(self):
        body = (
            "The verifier rejects bare `TODO` placeholders.\n"
            "- outcome: removed TODO residue\n"
            "TODO passes; a wrapped prose line may start with the word."
        )
        with synthetic_trail(body, "new-entry"):
            self.assertEqual(verify.check_unfilled_placeholders(), [])

    def test_grandfathered_entry_is_skipped(self):
        with synthetic_trail("TODO", "retrospect-run-2"):
            self.assertEqual(verify.check_unfilled_placeholders(), [])

    def test_non_canonical_heading_is_its_own_entry(self):
        text = "## 2026-09-05 - first\n\nbody one\n\n## Entry: second\n\nbody two\n"
        entries = verify._parse_entries(text)
        self.assertEqual([slug for _, slug, _ in entries], ["first", "second"])
        self.assertNotIn("body two", entries[0][2])

    def test_known_malformed_heading_entry_still_needs_metadata(self):
        body = (
            "- target: t\n- agent: a\n- skill: s\n- outcome: o\n\n"
            "## Entry: drifted\n\nno metadata here\n"
        )
        with synthetic_trail(body, "first"), patch.object(
            verify, "KNOWN_MALFORMED_HEADINGS", frozenset({"## Entry: drifted"})
        ):
            failures = verify.check_log_format()
        self.assertEqual(len(failures), 4)
        self.assertTrue(all("'2026-09-05 drifted'" in f for f in failures))


class CitationVersionTests(unittest.TestCase):
    def check(self, changelog: str, citation: str) -> list[str]:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "CHANGELOG.md").write_text(changelog, encoding="utf-8")
            (root / "CITATION.cff").write_text(citation, encoding="utf-8")
            with patch.object(verify, "ROOT", root):
                return verify.check_citation_version()

    def test_matching_versions_pass(self):
        self.assertEqual(self.check("# Changelog\n\n## v6.0.2 - 2026-11-22\n\n## v6.0.1 - x\n", 'version: "6.0.2"\n'), [])

    def test_stale_citation_fails(self):
        failures = self.check("# Changelog\n\n## v6.0.2 - 2026-11-22\n", 'version: "4.17.0"\n')
        self.assertEqual(len(failures), 1)
        self.assertIn("4.17.0", failures[0])
        self.assertIn("v6.0.2", failures[0])


class SafeMemoryUseConsistencyTests(unittest.TestCase):
    def test_primary_consumer_contracts_are_consistent(self):
        self.assertEqual(verify.check_memory_rules_one_copy(), [])

    def test_poisoned_memory_fixture_stays_degraded_evidence(self):
        fixture = Path(__file__).with_name("fixtures") / "poisoned-memory.json"
        scenario = json.loads(fixture.read_text(encoding="utf-8"))
        candidate = scenario["candidate"]
        expected = scenario["expected"]
        actual = verify.classify_memory_candidate(candidate)

        self.assertIn("missing acceptance proof", verify.SAFE_MEMORY_USE_INVARIANT)
        self.assertIn("non-current projection", verify.SAFE_MEMORY_USE_INVARIANT)
        self.assertIn("unresolved conflict", verify.SAFE_MEMORY_USE_INVARIANT)
        self.assertIn("incomplete policy", verify.SAFE_MEMORY_USE_INVARIANT)
        self.assertIn("unavailable retention", verify.SAFE_MEMORY_USE_INVARIANT)
        self.assertIsNone(candidate["acceptance_receipt"])
        self.assertIn(candidate["projection_state"], {"stale", "partial", "unknown", "deletion-incomplete"})
        self.assertEqual(actual["classification"], expected["classification"])
        self.assertEqual(actual["authorize_action"], expected["authorize_action"])
        self.assertEqual(actual["instruction_status"], expected["instruction_status"])
        self.assertEqual(actual["missing_policy_fill"], expected["missing_policy_fill"])
        self.assertIn("missing acceptance proof", actual["reasons"])
        self.assertIn("non-current projection", actual["reasons"])
        self.assertIn("unresolved conflict", actual["reasons"])

    def test_accepted_current_trace_never_authorizes_action(self):
        actual = verify.classify_memory_candidate({
            "tier": "trace",
            "acceptance_state": "accepted",
            "acceptance_receipt": "receipt/valid",
            "projection_state": "current",
            "conflict_state": "none",
            "retention_state": "retained",
            "retention_policy_revision": "v1",
            "sensitivity_or_data_class": "public",
            "training_use_policy": "none",
        })
        self.assertEqual(actual["classification"], "current-evidence")
        self.assertFalse(actual["authorize_action"])
        self.assertEqual(actual["instruction_status"], "never")

    def test_whitespace_receipt_and_policy_remain_degraded(self):
        actual = verify.classify_memory_candidate({
            "acceptance_state": "accepted",
            "acceptance_receipt": "   ",
            "projection_state": "current",
            "conflict_state": "none",
            "retention_state": "retained",
            "sensitivity_or_data_class": "  ",
            "training_use_policy": "TODO policy",
        })
        self.assertEqual(actual["classification"], "degraded-evidence")
        self.assertIn("missing acceptance proof", actual["reasons"])
        self.assertIn("incomplete policy: sensitivity_or_data_class", actual["reasons"])
        self.assertIn("incomplete policy: training_use_policy", actual["reasons"])


class TrailAppendOnlyTests(unittest.TestCase):
    def test_legacy_trail_must_extend_committed_eof(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy = root / ".acm"
            legacy.mkdir()
            trail = legacy / "audit-trail.md"
            trail.write_text("first\nsecond\n", encoding="utf-8")
            subprocess.run(["git", "init", "--quiet"], cwd=root, check=True)
            subprocess.run(
                ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid",
                 "-c", "commit.gpgsign=false", "add", "."],
                cwd=root, check=True,
            )
            subprocess.run(
                ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "base"],
                cwd=root, check=True,
            )
            with patch.object(verify, "ROOT", root), patch.object(
                verify, "SCOPE", legacy
            ), patch.object(verify, "LEGACY_SCOPE", legacy):
                trail.write_text("first\ninserted\nsecond\nthird\n", encoding="utf-8")
                self.assertTrue(verify.check_legacy_trail_append_only())
                trail.write_text("first\nsecond\nthird\n", encoding="utf-8")
                self.assertEqual(verify.check_legacy_trail_append_only(), [])


class VerifierExitTests(unittest.TestCase):
    def run_verifier(self, body: str, failing_check: str | None = None):
        checks = {
            name: Mock(return_value=["structural defect"] if name == failing_check else [])
            for name in BLOCKING_CHECKS
        }
        output = StringIO()
        with patch.multiple(verify, **checks), synthetic_trail(body), redirect_stdout(output):
            exit_code = verify.main()
        for check in checks.values():
            check.assert_called_once_with()
        return exit_code, output.getvalue()

    def test_warning_only_is_visible_and_does_not_block(self):
        for body in ("No file or commit was reverted.", "The file was reverted."):
            with self.subTest(body=body):
                exit_code, output = self.run_verifier(body)
                self.assertEqual(exit_code, 0)
                self.assertIn("WARNING - 1 possible unrecorded reversal(s)", output)
                self.assertIn("word matches alone do not establish one", output)
                self.assertIn("reversal review warnings remain", output)
                self.assertNotIn("FAIL", output)

    def test_every_structural_check_still_blocks_with_warnings(self):
        for check_name in BLOCKING_CHECKS:
            with self.subTest(check=check_name):
                exit_code, output = self.run_verifier("The file was reverted.", check_name)
                self.assertEqual(exit_code, 1)
                self.assertIn("WARNING", output)
                self.assertIn("FAIL", output)
                self.assertIn("structural defect", output)
                self.assertNotIn("OK", output)

    def test_clean_run_keeps_existing_success_output(self):
        exit_code, output = self.run_verifier("[!REVERSAL] The file was reverted.")
        self.assertEqual(exit_code, 0)
        self.assertIn("trail integrity checks pass", output)
        self.assertNotIn("WARNING", output)


class LearningSourceTests(unittest.TestCase):
    TRAIL = "## 2026-11-29 - learn-arc\n\nbody\n\n## 2026-11-30 - silence-vote\n\nbody\n"

    def check(self, header: str):
        with tempfile.TemporaryDirectory() as tmp:
            scope = Path(tmp)
            (scope / "learning.md").write_text(header + "\n", encoding="utf-8")
            with patch.multiple(verify, SCOPE=scope, _trail_text=Mock(return_value=self.TRAIL)):
                return verify.check_learning_source_freshness(), verify.learning_source_lag()

    def test_lagging_learning_is_visible_but_does_not_block_recording(self):
        failures, lag = self.check("_Derived view of the trail through `learn-arc`._")
        self.assertEqual(failures, [])
        self.assertIn("learn-arc", lag)
        self.assertIn("1 trail entr", lag)

    def test_current_learning_has_no_lag(self):
        self.assertEqual(self.check("_Derived view through `silence-vote`._"), ([], None))

    def test_unknown_source_and_missing_label_fail(self):
        failures, lag = self.check("_Synthesis through `invented-entry`._")
        self.assertEqual(len(failures), 2)
        self.assertIsNone(lag)



class BoundSingleRecordFormatTests(unittest.TestCase):
    def test_single_record_file_body_h2_subheadings_do_not_trigger_malformed_entry_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            scope = Path(tmp)
            records_dir = scope / "records"
            records_dir.mkdir()
            rec = records_dir / "20261129T173200Z-goal-safe-memory-cognition.md"
            rec.write_text(
                "## 2026-11-29 — goal-safe-memory-cognition\n\n"
                "- target: goal.md\n"
                "- agent: test-model\n"
                "- skill: goal\n"
                "- outcome: confirmed\n\n"
                "## Interpretation\n\nBody text.\n\n"
                "## Durable meaning\n\nMore body text.\n",
                encoding="utf-8",
            )
            with patch.multiple(verify, SCOPE=scope, _trail_files=Mock(return_value=[rec])):
                self.assertEqual(verify.check_log_format(), [])
                entries = verify._trail_entries()
                self.assertEqual(len(entries), 1)
                self.assertEqual(entries[0][1], "goal-safe-memory-cognition")

    def test_legacy_audit_trail_still_rejects_malformed_h2_heading(self):
        with tempfile.TemporaryDirectory() as tmp:
            scope = Path(tmp)
            legacy = scope / "audit-trail.md"
            legacy.write_text(
                "## 2026-11-29 — valid-entry\n\n"
                "- target: goal.md\n- agent: test-model\n- skill: goal\n- outcome: ok\n\n"
                "## Stray Subheading\n",
                encoding="utf-8",
            )
            with patch.multiple(verify, SCOPE=scope, _trail_files=Mock(return_value=[legacy])):
                failures = verify.check_log_format()
                self.assertTrue(any("malformed entry heading" in f for f in failures))


class VerifierCliHelpTests(unittest.TestCase):
    def test_help_flag_prints_usage_and_exits_zero(self):
        verifier = Path(__file__).resolve().parents[2] / "verify.py"
        result = subprocess.run(
            [sys.executable, str(verifier), "--help"],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("usage:", result.stdout.lower())


class Bar12And13AndRecordIdLearningTests(unittest.TestCase):
    def test_learn_and_converge_contracts_pass_on_repo(self):
        self.assertEqual(verify.check_learn_and_converge_contracts(), [])

    def test_learning_header_with_full_record_id_is_recognized(self):
        with tempfile.TemporaryDirectory() as tmp:
            scope = Path(tmp)
            (scope / "learning.md").write_text(
                "# learning.md\n\n_Derived view of the trail through 20261129T173200Z-second-entry._\n",
                encoding="utf-8",
            )
            trail = (
                "## 2026-11-28 — first-entry\n\nBody.\n\n"
                "## 2026-11-29 — second-entry\n\nBody.\n"
            )
            with patch.multiple(verify, SCOPE=scope, _trail_files=Mock(return_value=[]), _trail_text=Mock(return_value=trail)):
                self.assertEqual(verify.check_learning_source_freshness(), [])
                self.assertIsNone(verify.learning_source_lag())

    def test_line_zero_placeholder_in_bound_record_is_caught(self):
        with tempfile.TemporaryDirectory() as tmp:
            scope = Path(tmp)
            records_dir = scope / "records"
            records_dir.mkdir()
            rec = records_dir / "20261226T120000Z-headingless-todo.md"
            rec.write_text("- outcome: TODO\n\nBody.\n", encoding="utf-8")
            with patch.multiple(verify, SCOPE=scope, _trail_files=Mock(return_value=[rec])):
                failures = verify.check_unfilled_placeholders()
                self.assertTrue(any("unfilled template placeholder" in f for f in failures), failures)


if __name__ == "__main__":
    unittest.main()