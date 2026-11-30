import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "harness" / "tools" / "audit_iterations.py"


class AuditIterationsTests(unittest.TestCase):
    def test_audit_reproduces_frozen_claim_mismatch(self):
        output = subprocess.run(
            [sys.executable, str(SCRIPT), "--trail", str(ROOT / ".acm" / "audit-trail.md")],
            check=True, capture_output=True, text=True,
        )
        report = json.loads(output.stdout)
        self.assertEqual(report["claims"]["documented_self_targeted_runs_2026_08_20"], 377)
        self.assertEqual(report["claims"]["previously_slug_classified_self_improvement"], 314)
        self.assertEqual(report["claims"]["v3_entries_used_for_377_arithmetic"], 291)
        self.assertEqual(report["claims"]["v3_entries_used_for_previous_314_arithmetic"], 294)
        self.assertTrue(report["claims"]["arithmetic_consistency"])
        self.assertFalse(report["claims"]["claim_denominators_aligned"])
        self.assertEqual(report["claims"]["capability_classification_denominator"], 380)
        self.assertGreater(
            report["v3_snapshot_for_377"]["procedure_gap_count"], 0
        )
        self.assertNotIn("procedure_gaps", report["v3_snapshot_for_377"])

    def test_audit_does_not_treat_agent_record_as_independent_evidence(self):
        trail = self.audit_fixture()
        output = subprocess.run(
            [sys.executable, str(SCRIPT), "--trail", str(trail)],
            check=True, capture_output=True, text=True,
        )
        report = json.loads(output.stdout)
        snapshot = report["current_trail"]
        self.assertEqual(snapshot["full_procedure_records_with_todo"], 0)
        self.assertEqual(snapshot["independently_receipted_full_procedure_runs"], 0)

    def audit_fixture(self):
        import tempfile
        directory = Path(tempfile.mkdtemp(prefix="iteration-audit-"))
        trail = directory / "audit-trail.md"
        self.addCleanup(shutil.rmtree, directory, True)
        trail.write_text(
            """## 2026-08-01 - reported-run

- target: skills repo
- skill: improve

### Interpretation
text
### Examination
text
### Decision
text
### Prediction
text
### Action
text
### Reflection
text

- completes: reported-run-checkpoint
""",
            encoding="utf-8",
        )
        return trail


if __name__ == "__main__":
    unittest.main()
