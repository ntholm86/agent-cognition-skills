import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "memory_check", Path(__file__).resolve().parents[1] / "tools" / "memory_check.py"
)
memory_check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(memory_check)

COMMIT_A = "a" * 40
COMMIT_B = "b" * 40
GOOD_GOAL = (
    "# goal.md\n\n<!-- current-goal: complete -->\n\n## What this is\n\nx\n\n"
    "## Human gate\n\nThe author reviews every change.\n\n<!-- goal-history -->\n\n## History\n"
)
GOOD_RECORD = (
    "## 2026-11-22 — thing\n\n- record: 20261122T010203Z-thing\n- time: 2026-11-22T01.02.03Z\n- scope: memory-wide\n"
    "- agent: a\n- authority: the author\n- session: s1\n- mandate: memory at abc\n"
    "- sensitivity-or-data-class: public\n- retention-state: retained\n"
    "- retention-policy-revision: r1\n- training-use-policy: none\n"
    "- provenance: agent-self-report\n- source-or-derivation: source\n"
    "- conflict-state: none\n- projection-state: current\n"
    "- submission-state: local-create\n- acceptance-receipt: unknown/unavailable\n\n"
    "- independent-evidence-state: none\n- independent-evidence-receipt: none\n\n"
    "### Decision\n\n[!DECISION] x\n"
)

CURRENT_RECORD_FIELDS = (
    "- sensitivity-or-data-class: public\n"
    "- retention-state: retained\n"
    "- retention-policy-revision: r1\n"
    "- training-use-policy: none\n"
    "- provenance: agent-self-report\n"
    "- source-or-derivation: source\n"
    "- conflict-state: none\n"
    "- projection-state: current\n"
    "- submission-state: local-create\n"
    "- acceptance-receipt: unknown/unavailable\n"
)


class MemoryCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / ".acm-root").write_text("", encoding="utf-8")
        self.addCleanup(self.tmp.cleanup)

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def binding(self, repo, commits, id=None):
        self.write(f"repositories/{repo}/repository.json", json.dumps({"id": id or repo, "root_commits": commits}))

    def run_check(self):
        return memory_check.check(self.root)

    def test_a_valid_memory_passes(self):
        self.write("goal.md", GOOD_GOAL)
        self.write("records/20261122T010203Z-thing.md", GOOD_RECORD)
        self.binding("r", [COMMIT_A])
        self.write("repositories/r/goal.md", GOOD_GOAL)
        self.write("repositories/r/tasks/t/goal.md", GOOD_GOAL)
        self.assertEqual(self.run_check(), ([], []))

    def test_root_skills_is_a_valid_derived_output_scope(self):
        self.write("skills/goal.md", GOOD_GOAL)
        self.write("skills/records/20261122T010203Z-thing.md", GOOD_RECORD)
        names = {p.relative_to(self.root).as_posix() for p in memory_check.scopes(self.root)}
        self.assertIn("skills", names)
        self.assertEqual(self.run_check(), ([], []))

    def test_a_record_file_may_omit_its_heading_but_not_add_a_second_entry(self):
        headless = GOOD_RECORD.split("\n\n", 1)[1]
        self.write("records/20261122T010203Z-thing.md", headless)
        self.assertEqual(self.run_check(), ([], []))
        self.write("records/20261122T010203Z-thing.md", GOOD_RECORD + "\n## 2026-11-22 — second\n\nx\n")
        failures, _ = self.run_check()
        self.assertTrue(any("only one entry heading" in f for f in failures), failures)

    def test_missing_marker_hidden_folder_and_retired_name_fail(self):
        (self.root / ".acm-root").unlink()
        self.write("repositories/r/.acm/x.md", "x")
        self.write("repositories/r/orientation.md", "old")
        self.write("repositories/r/destination.md", "old")
        self.write("repositories/r/mission.md", "old")
        failures, _ = self.run_check()
        joined = "\n".join(failures)
        self.assertIn("no .acm-root", joined)
        self.assertIn("hidden .acm/", joined)
        self.assertIn("retired file name", joined)
        self.assertIn("repositories/r/mission.md: retired file name", joined)

    def test_goal_without_a_gate_or_with_misordered_markers_fails(self):
        self.write("goal.md", GOOD_GOAL.replace("## Human gate", "## Something else"))
        self.write("repositories/r/goal.md", "<!-- goal-history -->\n<!-- current-goal: complete -->\n")
        failures, _ = self.run_check()
        self.assertTrue(any("Human gate" in f for f in failures))
        self.assertTrue(any("in that order" in f for f in failures))

    def test_a_gate_in_the_history_does_not_count(self):
        self.write("goal.md", GOOD_GOAL.replace("## Human gate", "## Gate").replace("## History", "## Human gate"))
        failures, _ = self.run_check()
        self.assertTrue(any("Human gate" in f for f in failures))

    def test_an_empty_gate_fails_and_an_unfilled_stub_warns(self):
        self.write("goal.md", GOOD_GOAL.replace("The author reviews every change.", ""))
        self.write("records/20261122T010203Z-thing.md", GOOD_RECORD.replace("- agent: a", "- agent: TODO (model)"))
        failures, warnings = self.run_check()
        self.assertTrue(any("is empty" in f for f in failures))
        self.assertTrue(any("unfilled stub field" in w and "agent" in w for w in warnings))

    def test_an_unfilled_body_placeholder_warns(self):
        self.write(
            "records/20261122T010203Z-thing.md",
            GOOD_RECORD + "\n### Action\n\nTODO - detail what was done.\n",
        )
        failures, warnings = self.run_check()
        self.assertEqual(failures, [])
        self.assertTrue(
            any("unfilled template placeholder" in warning for warning in warnings),
            warnings,
        )

    def test_bindings_must_be_valid_and_unambiguous(self):
        self.binding("one", [COMMIT_A])
        self.binding("two", [COMMIT_A, COMMIT_B])
        self.binding("three", ["short"])
        self.binding("four", [COMMIT_B], id="other")
        failures, _ = self.run_check()
        joined = "\n".join(failures)
        self.assertIn("ambiguous binding", joined)
        self.assertIn("40-hex", joined)
        self.assertIn("differs from the folder name", joined)

    def test_record_names_and_identifiers(self):
        self.write("records/notes.md", "## 2026-11-22 — x\n")
        self.write("records/20261122T010203Z-other.md", GOOD_RECORD)
        self.write("records/20261122T010205Z-multi.md", GOOD_RECORD.replace("20261122T010203Z-thing", "20261122T010205Z-multi") + "\n## 2026-11-22 — extra\n")
        failures, _ = self.run_check()
        joined = "\n".join(failures)
        self.assertIn("records/notes.md", joined)
        self.assertIn("differs from the file name", joined)
        self.assertIn("only one entry heading", joined)

    def test_missing_attribution_is_only_a_warning(self):
        self.write("records/20261122T010203Z-thing.md", "## 2026-11-22 — thing\n\n- record: 20261122T010203Z-thing\n\n### Decision\n")
        failures, warnings = self.run_check()
        self.assertEqual(failures, [])
        self.assertEqual(len(warnings), 2)
        self.assertIn("authority", warnings[0])

    def test_accepted_without_receipt_fails_and_missing_state_warns(self):
        forged = GOOD_RECORD.replace(
            "\n\n### Decision",
            "\n" + CURRENT_RECORD_FIELDS.replace(
                "- submission-state: local-create", "- submission-state: accepted"
            ) + "\n### Decision",
        )
        self.write("records/20261122T010203Z-thing.md", forged)
        failures, warnings = self.run_check()
        self.assertTrue(any("accepted" in failure and "receipt" in failure for failure in failures))

        self.write(
            "records/20261122T010203Z-thing.md",
            GOOD_RECORD.replace("- independent-evidence-receipt: none\n", ""),
        )
        _, warnings = self.run_check()
        self.assertTrue(any("ACM state field" in warning for warning in warnings))

    def test_actor_mode_is_human_guided_or_autonomous(self):
        for mode in ("human-guided", "autonomous"):
            self.write("records/20261122T010203Z-thing.md", GOOD_RECORD.replace("- agent: a\n", f"- agent: a\n- actor-mode: {mode}\n"))
            self.assertEqual(self.run_check()[0], [])
        self.write("records/20261122T010203Z-thing.md", GOOD_RECORD.replace("- agent: a\n", "- agent: a\n- actor-mode: trusted\n"))
        failures, _ = self.run_check()
        self.assertEqual(len(failures), 1)
        self.assertIn("human-guided or autonomous", failures[0])

    def test_an_unknown_record_format_fails_and_a_missing_one_is_format_one(self):
        self.write("records/20261122T010203Z-thing.md", GOOD_RECORD.replace("- time:", "- format: 9\n- time:"))
        self.write(
            "records/20261122T010204Z-old.md",
            GOOD_RECORD.replace("20261122T010203Z-thing", "20261122T010204Z-old").replace("01.02.03Z", "01.02.04Z").replace("01:02:03Z", "01:02:04Z"),
        )
        failures, _ = self.run_check()
        self.assertEqual(len(failures), 1)
        self.assertIn("format: 9", failures[0])

    def test_a_code_folder_named_drafts_is_a_path_scope(self):
        self.write("repositories/r/paths/drafts/goal.md", GOOD_GOAL)
        self.write("repositories/r/paths/paths/goal.md", GOOD_GOAL)
        names = {p.relative_to(self.root).as_posix() for p in memory_check.scopes(self.root)}
        self.assertIn("repositories/r/paths/drafts", names)
        self.assertIn("repositories/r/paths/paths", names)

    def test_history_fails_when_it_cannot_be_checked(self):
        self.assertIn("not a git repository", memory_check.history_failures(self.root)[0])

    def test_a_symbolic_link_in_the_memory_fails(self):
        self.write("target.md", "x")
        try:
            (self.root / "link.md").symlink_to(self.root / "target.md")
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are not available here")
        failures, _ = self.run_check()
        self.assertTrue(any("link.md" in f and "symbolic link" in f for f in failures))

    def test_history_finds_an_edited_record_until_a_later_record_acknowledges_it(self):
        import subprocess

        def git(*arguments):
            return subprocess.run(
                ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *arguments],
                cwd=self.root, capture_output=True, text=True, check=True,
            ).stdout.strip()

        git("init", "--quiet")
        self.write("records/20261122T010203Z-thing.md", GOOD_RECORD)
        git("add", "."); git("commit", "--quiet", "-m", "accept")
        self.write("records/20261122T010203Z-thing.md", GOOD_RECORD + "\nedited\n")
        git("add", "."); git("commit", "--quiet", "-m", "edit")
        found = memory_check.history_failures(self.root)
        self.assertEqual(len(found), 1)
        self.assertIn("modified", found[0])
        self.assertEqual(memory_check.check(self.root)[0], [])  # history is only checked when asked for
        sha = git("rev-parse", "HEAD")[:7]
        self.write(
            "records/20261122T020304Z-override.md",
            GOOD_RECORD.replace("20261122T010203Z-thing", "20261122T020304Z-override").replace("- time:", f"- overrides: {sha}\n- time:"),
        )
        git("add", "."); git("commit", "--quiet", "-m", "acknowledge")
        self.assertEqual(memory_check.history_failures(self.root), [])

    def test_history_warns_for_a_record_named_after_its_own_first_commit(self):
        import os
        import subprocess

        def commit(message, when):
            env = {**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
            for arguments in (["add", "."], ["commit", "--quiet", "-m", message]):
                subprocess.run(
                    ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *arguments],
                    cwd=self.root, env=env, capture_output=True, text=True, check=True,
                )

        subprocess.run(["git", "init", "--quiet"], cwd=self.root, check=True)
        self.write("records/20261122T010203Z-honest.md", GOOD_RECORD.replace("20261122T010203Z-thing", "20261122T010203Z-honest"))
        commit("honest", "2026-11-22T01:05:00+00:00")
        self.write("records/20261122T040000Z-future.md", GOOD_RECORD.replace("20261122T010203Z-thing", "20261122T040000Z-future"))
        commit("future", "2026-11-22T01:10:00+00:00")
        warnings = memory_check.record_time_warnings(self.root)
        self.assertEqual(len(warnings), 1)
        self.assertIn("20261122T040000Z-future.md", warnings[0])
        self.assertIn("170 min after", warnings[0])
        self.assertEqual(memory_check.history_failures(self.root), [])

    def test_a_learning_view_must_be_labelled_and_not_older_than_its_scope_records(self):
        self.write("learning.md", "# learning.md\n\nclaims\n")
        self.write("records/20261122T010203Z-thing.md", GOOD_RECORD)
        _, warnings = self.run_check()
        self.assertTrue(any("not labelled a derived view" in w for w in warnings))
        self.write("learning.md", "# learning.md\n\n_Derived view of the trail at 20261122T010203Z-thing; written by the agent_\n")
        self.assertEqual(self.run_check(), ([], []))
        self.write("records/20261122T020304Z-newer.md", GOOD_RECORD.replace("20261122T010203Z-thing", "20261122T020304Z-newer"))
        _, warnings = self.run_check()
        self.assertTrue(any("stale" in w and "20261122T020304Z-newer" in w for w in warnings))

    def test_scopes_under_paths_and_tasks_are_found(self):
        self.write("repositories/r/paths/src/area/goal.md", GOOD_GOAL)
        self.write("repositories/r/paths/src/area/tasks/t/goal.md", GOOD_GOAL)
        self.write("repositories/r/paths/src/area/records/readme.md", "x")
        names = {p.relative_to(self.root).as_posix() for p in memory_check.scopes(self.root)}
        self.assertIn("repositories/r/paths/src/area", names)
        self.assertIn("repositories/r/paths/src/area/tasks/t", names)
        failures, _ = self.run_check()
        self.assertTrue(any("readme.md" in f for f in failures))

    def test_mismatched_time_or_heading_date_in_record_is_rejected_and_unreferenced_learning_warns(self):
        self.write(
            "records/20261121T010203Z-time-drift.md",
            "## 2020-01-01 — time-drift\n\n"
            "- record: 20261121T010203Z-time-drift\n"
            "- format: 1\n"
            "- time: 2020-01-01T00:00:00Z\n"
            "- actor-mode: human-guided\n"
            "- target: t\n- agent: a\n- skill: s\n- outcome: o\n",
        )
        self.write(
            "learning.md",
            "# learning.md\n\n_Derived view through `time-drift` (no record id)._\n",
        )
        failures, warnings = self.run_check()
        self.assertTrue(any("differs from the time in the file name" in f for f in failures), failures)
        self.assertTrue(any("differs from the date in the file name" in f for f in failures), failures)
        self.assertTrue(any("does not name a source record id" in w for w in warnings), warnings)

    def test_non_utc_offset_that_disagrees_with_filename_utc_is_rejected(self):
        self.write(
            "records/20261226T140000Z-offset-drift.md",
            "## 2026-12-26 — offset-drift\n\n"
            "- record: 20261226T140000Z-offset-drift\n"
            "- format: 1\n"
            "- time: 2026-12-26T14:00:00+05:00\n"
            "- actor-mode: human-guided\n"
            "- target: t\n- agent: a\n- skill: s\n- outcome: o\n",
        )
        failures, _ = self.run_check()
        self.assertTrue(any("differs from the time in the file name" in f for f in failures), failures)

    def test_invalid_calendar_date_and_backdated_position_inversion_warn(self):
        import os as _os
        import subprocess as _sp
        _sp.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        _sp.run(["git", "-C", str(self.root), "config", "user.email", "t@e.com"], check=True)
        _sp.run(["git", "-C", str(self.root), "config", "user.name", "T"], check=True)
        def _commit(msg: str, date: str) -> None:
            env = {**_os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
            _sp.run(["git", "-C", str(self.root), "add", "-A"], check=True, env=env)
            _sp.run(["git", "-C", str(self.root), "commit", "-q", "-m", msg], check=True, env=env)

        self.write(
            "records/20261122T120000Z-newer-first.md",
            GOOD_RECORD.replace("20261122T010203Z-thing", "20261122T120000Z-newer-first")
            .replace("01.02.03Z", "12.00.00Z").replace("01:02:03Z", "12:00:00Z"),
        )
        _commit("add newer", "2026-11-22T12:00:00Z")
        self.write(
            "records/20261122T100000Z-backdated-later.md",
            GOOD_RECORD.replace("20261122T010203Z-thing", "20261122T100000Z-backdated-later")
            .replace("01.02.03Z", "10.00.00Z").replace("01:02:03Z", "10:00:00Z"),
        )
        self.write(
            "records/20260230T010203Z-impossible-date.md",
            GOOD_RECORD.replace("20261122T010203Z-thing", "20260230T010203Z-impossible-date")
            .replace("2026-11-22", "2026-02-30"),
        )
        _commit("add backdated and invalid date", "2026-11-22T13:00:00Z")
        warnings = memory_check.record_time_warnings(self.root)
        self.assertTrue(any("not a valid UTC calendar date" in w for w in warnings), warnings)
        self.assertTrue(any("filename order contradicts commit order" in w for w in warnings), warnings)


if __name__ == "__main__":
    unittest.main()
