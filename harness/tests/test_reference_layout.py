import importlib.util
import json
import os
import re
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _acm_examples():
    root = Path(os.environ.get("ACM_SPEC_DIR") or Path(__file__).resolve().parents[3] / "agent-context-memory")
    path = root / "reference-layout" / "conformance.json"
    if not path.is_file():
        raise AssertionError(
            f"ACM reference-layout examples not found at {path}: clone agent-context-memory "
            "beside this repository or set ACM_SPEC_DIR"
        )
    return json.loads(path.read_text(encoding="utf-8"))


class ReferenceLayoutTests(unittest.TestCase):
    """ACM's reference-layout examples, the same file AI Steward runs, so the copies cannot drift."""

    def setUp(self):
        self.examples = _acm_examples()
        self.memory_check = _load("memory_check")

    def test_a_new_record_stub_carries_every_required_field(self):
        record = _load("record")
        fields = set(re.findall(r"^- ([a-z-]+):", record.RECORD_HEADER, re.M))
        required = set(self.examples["record_envelope"]["required_fields"])
        self.assertEqual(required - fields, set())

    def test_the_checker_checks_only_required_fields_and_known_values(self):
        envelope = self.examples["record_envelope"]
        checked = set(self.memory_check.ATTRIBUTION) | set(self.memory_check.STATE_FIELDS)
        self.assertEqual(checked - set(envelope["required_fields"]), set())
        self.assertEqual(self.memory_check.ACTOR_MODES, set(envelope["allowed_values"]["actor-mode"]))

    def test_goal_markers(self):
        for case in self.examples["goal_markers"]["cases"]:
            with self.subTest(case["name"]):
                self.assertEqual(
                    self.memory_check.current_section(case["text"]), (case["current"], case["well_formed"])
                )


if __name__ == "__main__":
    unittest.main()
