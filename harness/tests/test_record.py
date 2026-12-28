import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


RECORD = Path(__file__).resolve().parents[1] / "tools" / "record.py"
SPEC = importlib.util.spec_from_file_location("trail_record", RECORD)
record = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(record)

ENTRY = "## {date} \u2014 {slug}\n\n- target: t\n- agent: unknown\n- skill: trail\n- outcome: {slug} done\n"


class MemoryFixture(unittest.TestCase):
    def setUp(self):
        # Fixtures live beside the tests, not in a system temporary directory.
        self.temporary = tempfile.TemporaryDirectory(prefix="_record-test-", dir=Path(__file__).parent)
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.registry = self.base / "memories"

    def git(self, cwd, *arguments):
        return subprocess.run(
            ["git", "-c", "user.name=Record Test", "-c", "user.email=record-test@example.invalid",
             "-c", "commit.gpgsign=false", *arguments],
            cwd=cwd, capture_output=True, text=True, check=True,
        ).stdout.strip()

    def work_repo(self, relative, message="root"):
        path = self.base / relative
        path.mkdir(parents=True)
        self.git(path, "init", "--quiet")
        self.git(path, "commit", "--quiet", "--allow-empty", "-m", message)
        return path, self.git(path, "rev-list", "--max-parents=0", "HEAD")

    def memory_repo(self, name, bindings):
        memory = self.base / name
        memory.mkdir()
        (memory / ".acm-root").write_text("", encoding="utf-8")
        for repo_id, root in bindings.items():
            folder = memory / "repositories" / repo_id
            folder.mkdir(parents=True)
            (folder / "repository.json").write_text(
                json.dumps({"id": repo_id, "root_commits": [root], "locators": []}), encoding="utf-8"
            )
        return memory

    def register(self, *memories):
        self.registry.write_text("".join(f"{m}\n" for m in memories), encoding="utf-8")

    def run_record(self, cwd, *arguments):
        env = {k: v for k, v in os.environ.items() if k not in ("RECORD_ROOT", "ACM_SCOPE")}
        env["ACM_MEMORIES_FILE"] = str(self.registry)
        return subprocess.run(
            [sys.executable, str(RECORD), *arguments], cwd=cwd, env=env,
            capture_output=True, text=True, encoding="utf-8",
        )

    def outside_repository(self):
        outside = tempfile.TemporaryDirectory(prefix="record-wide-")
        self.addCleanup(outside.cleanup)
        return Path(outside.name)

    def assert_resolves(self, cwd, scope):
        result = self.run_record(cwd, "resolve")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(Path(result.stdout.strip()).resolve(), scope.resolve())


class ResolutionTests(MemoryFixture):
    def test_the_memory_repository_resolves_itself_and_its_skills_scope(self):
        memory = self.memory_repo("memory", {})
        self.git(memory, "init", "--quiet")
        self.git(memory, "commit", "--quiet", "--allow-empty", "-m", "memory")
        self.register(memory)
        self.assert_resolves(memory, memory)
        result = self.run_record(memory, "--scope", "skills", "resolve")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(Path(result.stdout.strip()).resolve(), (memory / "skills").resolve())

        body = self.base / "skills-body.md"
        body.write_text(
            "## 2026-12-08 — skill\n\n- target: t\n\n### Decision\n\n[!DECISION] x\n",
            encoding="utf-8",
        )
        made = self.run_record(memory, "--scope", "skills", "new", "--slug", "skill", "--body-file", str(body))
        self.assertEqual(made.returncode, 0, made.stderr)
        [written] = list((memory / "skills" / "records").glob("*-skill.md"))
        text = written.read_text(encoding="utf-8")
        self.assertIn("- scope: skills\n", text)
        self.assertIn("- repository: none (memory-wide)\n", text)

    def test_work_outside_a_repository_uses_the_memory_wide_scope(self):
        memory = self.memory_repo("memory", {})
        self.register(memory)
        plain = self.outside_repository()
        self.assert_resolves(plain, memory)
        task = memory / "tasks" / "eaom"
        task.mkdir(parents=True)
        result = self.run_record(plain, "--scope", "eaom", "resolve")
        self.assertEqual(Path(result.stdout.strip()).resolve(), task.resolve(), result.stderr)
        body = self.base / "body.md"
        body.write_text("- target: t\n\n### Decision\n\n[!DECISION] x\n", encoding="utf-8")
        made = self.run_record(plain, "--scope", "eaom", "new", "--slug", "wide", "--body-file", str(body))
        self.assertEqual(made.returncode, 1, made.stdout)  # a finished body still needs its heading
        body.write_text("## 2026-11-30 \u2014 wide\n\n- target: t\n\n### Decision\n\n[!DECISION] x\n", encoding="utf-8")
        made = self.run_record(plain, "--scope", "eaom", "new", "--slug", "wide", "--body-file", str(body))
        self.assertEqual(made.returncode, 0, made.stderr)
        [written] = list((task / "records").glob("*-wide.md"))
        text = written.read_text(encoding="utf-8")
        self.assertIn("- repository: none (memory-wide)\n", text)
        self.assertIn("- scope: tasks/eaom\n", text)
        self.assertIn("- sensitivity-or-data-class: unresolved\n", text)

    def test_work_outside_a_repository_can_target_the_skills_scope(self):
        memory = self.memory_repo("memory", {})
        self.register(memory)
        plain = self.outside_repository()
        result = self.run_record(plain, "--scope", "skills", "resolve")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(Path(result.stdout.strip()).resolve(), (memory / "skills").resolve())

    def test_memory_wide_work_needs_one_named_memory_and_never_takes_an_unbound_repository(self):
        first = self.memory_repo("first", {})
        second = self.memory_repo("second", {})
        self.register(first, second)
        plain = self.outside_repository()
        self.assertEqual(self.run_record(plain, "resolve").returncode, 3)
        named = self.run_record(plain, "--memory", str(second), "resolve")
        self.assertEqual(Path(named.stdout.strip()).resolve(), second.resolve(), named.stderr)
        work, _ = self.work_repo("unbound-work")
        self.register(first)
        self.assertEqual(self.run_record(work, "resolve").returncode, 2)
    def test_a_clone_that_shares_the_root_commit_but_not_the_locator_is_ambiguous(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        binding = memory / "repositories" / "work" / "repository.json"
        data = json.loads(binding.read_text(encoding="utf-8"))
        data["locators"] = ["https://example.invalid/me/work"]
        binding.write_text(json.dumps(data), encoding="utf-8")
        self.register(memory)
        self.git(work, "remote", "add", "origin", "https://example.invalid/someone-else/work.git")
        result = self.run_record(work, "resolve")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ambiguous", result.stderr)
        self.assertIn("fork or a copy", result.stderr)
        self.git(work, "remote", "set-url", "origin", "https://EXAMPLE.invalid/me/work.git/")
        self.assert_resolves(work, memory / "repositories" / "work")

    def test_root_commit_binding_survives_a_renamed_clone(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        scope = memory / "repositories" / "work"
        self.assert_resolves(work, scope)
        clone = self.base / "renamed-clone"
        self.git(self.base, "clone", "--quiet", str(work), str(clone))
        self.assert_resolves(clone, scope)

    def test_same_named_repositories_with_different_roots_are_not_conflated(self):
        first, first_root = self.work_repo("a/project", "first")
        second, second_root = self.work_repo("b/project", "second")
        memory = self.memory_repo("memory", {"project": first_root})
        self.register(memory)
        self.assert_resolves(first, memory / "repositories" / "project")
        unbound = self.run_record(second, "resolve")
        self.assertEqual(unbound.returncode, 2)
        self.assertIn("unbound", unbound.stderr)

    def test_zero_matches_is_unbound(self):
        work, _ = self.work_repo("work")
        self.register(self.memory_repo("memory", {"other": "0" * 40}))
        result = self.run_record(work, "resolve")
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.startswith("unbound:"), result.stderr)
        self.assertEqual(result.stdout, "")

    def test_two_matching_bindings_are_ambiguous(self):
        work, root = self.work_repo("work")
        self.register(self.memory_repo("one", {"work": root}), self.memory_repo("two", {"copy": root}))
        result = self.run_record(work, "resolve")
        self.assertEqual(result.returncode, 3)
        self.assertTrue(result.stderr.startswith("ambiguous:"), result.stderr)

    def test_missing_registry_is_unbound_and_missing_memory_is_unavailable(self):
        work, _ = self.work_repo("work")
        missing = self.run_record(work, "resolve")
        self.assertEqual(missing.returncode, 2)
        self.assertIn("no memory registry", missing.stderr)
        self.register(self.base / "not-a-memory")
        unavailable = self.run_record(work, "resolve")
        self.assertEqual(unavailable.returncode, 4)
        self.assertIn("no .acm-root", unavailable.stderr)


class RecordingTests(MemoryFixture):
    def test_create_only_acceptance_is_idempotent_and_never_overwrites(self):
        trail = self.base / "records"
        first, created = record._create_record(trail, "20261121T000000Z", "slug", lambda rid: "one\n")
        self.assertTrue(created)
        again, created = record._create_record(trail, "20261121T000000Z", "slug", lambda rid: "one\n")
        self.assertEqual((again, created), (first, False))
        with self.assertRaises(RuntimeError):
            record._create_record(trail, "20261121T000000Z", "slug", lambda rid: "two\n")
        self.assertEqual(first.read_text(encoding="utf-8"), "one\n")
        self.assertEqual(len(list(trail.glob("*.md"))), 1)

    def test_bound_new_creates_an_attributed_record_and_nothing_in_the_work_repo(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.git(memory, "init", "--quiet")
        self.git(memory, "add", ".")
        self.git(memory, "commit", "--quiet", "-m", "memory")
        self.register(memory)
        result = self.run_record(work, "new", "--slug", "First Change", "--skill", "record")
        self.assertEqual(result.returncode, 0, result.stderr)
        records = list((memory / "repositories" / "work" / "records").glob("*.md"))
        self.assertEqual(len(records), 1)
        self.assertRegex(records[0].name, r"^\d{8}T\d{6}Z-first-change\.md$")
        text = records[0].read_text(encoding="utf-8")
        self.assertIn(f"- record: {records[0].stem}\n", text)
        self.assertIn("- format: 1\n", text)
        self.assertIn("- scope: repositories/work\n", text)
        self.assertIn(f"- repository: work @ {root}\n", text)
        self.assertIn("- mandate: none\n", text)
        self.assertIn("- sensitivity-or-data-class: TODO", text)
        self.assertIn("- submission-state: TODO", text)
        self.assertIn("- acceptance-receipt: TODO", text)
        self.assertIn("submission-state: local-create", result.stdout)
        self.assertFalse((work / ".acm").exists())

    def test_a_finished_body_gets_the_header_lines_the_tool_knows(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        body = self.base / "body.md"
        body.write_text("## 2026-11-23 \u2014 done\n\n- target: t\n- agent: unknown\n\n### Decision\n\n[!DECISION] x\n", encoding="utf-8")
        result = self.run_record(work, "new", "--slug", "done", "--body-file", str(body))
        self.assertEqual(result.returncode, 0, result.stderr)
        written = next((memory / "repositories" / "work" / "records").glob("*.md"))
        text = written.read_text(encoding="utf-8")
        self.assertIn(f"- record: {written.stem}\n", text)
        self.assertIn("- format: 1\n", text)
        self.assertIn("- scope: repositories/work\n", text)
        self.assertIn(f"- repository: work @ {root}\n", text)
        self.assertIn("- target: t\n- agent: unknown\n", text)
        self.assertIn("- actor-mode: human-guided\n", text)
        self.assertIn("- sensitivity-or-data-class: unresolved\n", text)
        self.assertIn("- submission-state: local-create\n", text)
        self.assertIn("- acceptance-receipt: unknown/unavailable\n", text)
        self.assertLess(text.index("- record:"), text.index("- target:"))

    def test_finished_body_keeps_explicit_policy_values(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        body = self.base / "explicit-body.md"
        body.write_text(
            "## 2026-11-23 — explicit\n\n"
            "- target: t\n"
            "- agent: unknown\n"
            "- actor-mode: autonomous\n"
            "- sensitivity-or-data-class: public\n"
            "- submission-state: quarantined\n"
            "- acceptance-receipt: review/123\n",
            encoding="utf-8",
        )
        result = self.run_record(work, "new", "--slug", "explicit", "--body-file", str(body))
        self.assertEqual(result.returncode, 0, result.stderr)
        text = next((memory / "repositories" / "work" / "records").glob("*.md")).read_text(encoding="utf-8")
        self.assertIn("- sensitivity-or-data-class: public\n", text)
        self.assertIn("- actor-mode: autonomous\n", text)
        self.assertNotIn("human-guided", text)
        self.assertIn("- submission-state: quarantined\n", text)
        self.assertIn("- acceptance-receipt: review/123\n", text)

    def test_finished_body_cannot_self_declare_accepted_without_receipt(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        body = self.base / "forged-accepted.md"
        body.write_text(
            "## 2026-11-23 — forged\n\n"
            "- target: t\n"
            "- agent: unknown\n"
            "- submission-state: accepted\n"
            "- acceptance-receipt: unknown/unavailable\n",
            encoding="utf-8",
        )
        result = self.run_record(work, "new", "--slug", "forged", "--body-file", str(body))
        self.assertEqual(result.returncode, 1)
        self.assertIn("cannot self-declare submission-state: accepted", result.stderr)
        self.assertEqual(list((memory / "repositories" / "work").glob("records/*.md")), [])

    def test_finished_body_cannot_hide_accepted_after_blank_line(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        body = self.base / "hidden-accepted.md"
        body.write_text(
            "## 2026-11-23 — hidden\n\n"
            "- target: t\n\n"
            "- submission-state: accepted\n"
            "- acceptance-receipt: forged-123\n",
            encoding="utf-8",
        )
        result = self.run_record(work, "new", "--slug", "hidden", "--body-file", str(body))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("cannot self-declare submission-state: accepted", result.stderr)

    def test_derived_markers_preserve_multiline_and_tag_degraded_state(self):
        text = (
            "## 2026-11-29 — degraded\n\n"
            "- target: t\n- outcome: done\n- delta: x\n"
            "- submission-state: unknown/unavailable\n"
            "- acceptance-receipt: unknown/unavailable\n"
            "- projection-state: stale\n"
            "- conflict-state: unresolved\n"
            "- retention-state: unresolved\n"
            "- sensitivity-or-data-class: unresolved\n"
            "- training-use-policy: unresolved\n\n"
            "[!REALIZATION] first line\n"
            "continues on the next physical line\n"
        )
        entries = record._parse_entries(text)
        rendered = record._render_markers(entries, markdown=True)
        self.assertIn("first line continues on the next physical line", rendered)
        self.assertIn("[DEGRADED:", rendered)
        self.assertIn("projection=stale", rendered)

    def test_derived_markers_include_operator_corrections(self):
        text = (
            "## 2026-12-28 — correction\n\n"
            "- target: visual raster\n"
            "- outcome: changed\n\n"
            "[!CORRECTION] Operator rejected the partial second KPI row.\n"
        )
        rendered = record._render_markers(record._parse_entries(text), markdown=True)
        self.assertIn("[!CORRECTION]", rendered)
        self.assertIn("partial second KPI row", rendered)
        self.assertIn("1 corrections", rendered)

    def test_rejected_and_quarantined_markers_do_not_enter_default_projection(self):
        text = ""
        for slug, state in (("rejected", "rejected"), ("quarantined", "quarantined")):
            text += (
                f"## 2026-11-29 — {slug}\n\n"
                "- target: t\n- outcome: done\n- delta: x\n"
                f"- submission-state: {state}\n"
                "- acceptance-receipt: none\n"
                "- projection-state: current\n"
                "- conflict-state: none\n"
                "- retention-state: retained\n"
                "- sensitivity-or-data-class: public\n"
                "- training-use-policy: none\n\n"
                f"[!REALIZATION] hidden {slug}\n\n"
            )
        rendered = record._render_markers(record._parse_entries(text), markdown=True)
        self.assertNotIn("hidden rejected", rendered)
        self.assertNotIn("hidden quarantined", rendered)

    def test_summary_and_index_do_not_leak_trailing_excluded_records(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        records = memory / "repositories" / "work" / "records"
        records.mkdir(parents=True)
        (records / "20261129T000000Z-clean.md").write_text(
            "## 2026-11-29 — clean\n\n"
            "- target: t\n- outcome: changed\n- delta: x\n"
            "- submission-state: accepted\n- acceptance-receipt: rec-1\n"
            "- projection-state: current\n- conflict-state: none\n"
            "- retention-state: retained\n- retention-policy-revision: v1\n- sensitivity-or-data-class: public\n"
            "- training-use-policy: none\n\n"
            "### Action\n\nclean body\n",
            encoding="utf-8",
        )
        (records / "20261130T000000Z-quarantined.md").write_text(
            "## 2026-11-30 — quarantined\n\n"
            "- target: t\n- outcome: bounded silence\n- delta: none\n"
            "- submission-state: quarantined\n- acceptance-receipt: none\n\n"
            "### Action\n\nPOISONED QUARANTINED PAYLOAD\n",
            encoding="utf-8",
        )
        summary = self.run_record(work, "summary")
        self.assertEqual(summary.returncode, 0, summary.stderr)
        self.assertIn("clean body", summary.stdout)
        self.assertNotIn("POISONED QUARANTINED PAYLOAD", summary.stdout)
        self.assertNotIn("DEGRADED:", summary.stdout)

        index = self.run_record(work, "index")
        self.assertEqual(index.returncode, 0, index.stderr)
        self.assertIn("1 runs total — 1 with changes, 0 silence", index.stdout)
        self.assertNotIn("quarantined", index.stdout)

    def test_an_omitted_policy_field_reads_missing_not_unresolved(self):
        omitted = record._parse_entries(
            "## 2026-11-30 \u2014 omitted\n\n- submission-state: local-legacy\n- provenance: agent-self-report\n"
        )[0]
        reasons = record._entry_degradation(omitted)
        for key in ("retention", "sensitivity-or-data-class", "training-use-policy"):
            self.assertIn(f"{key}=missing", reasons)
        declared = record._parse_entries(
            "## 2026-11-30 \u2014 declared\n\n- submission-state: local-legacy\n- retention-state: unresolved\n"
            "- sensitivity-or-data-class: unresolved\n- training-use-policy: unresolved\n"
        )[0]
        reasons = record._entry_degradation(declared)
        self.assertIn("sensitivity-or-data-class=unresolved", reasons)
        self.assertNotIn("sensitivity-or-data-class=missing", reasons)

    def test_blank_and_duplicate_state_headers_fail_closed(self):
        blank = (
            "## 2026-11-30 — blank\n\n"
            "- submission-state: \n"
            "- projection-state:   \n"
            "- conflict-state: \n"
            "- retention-state: retained\n"
            "- sensitivity-or-data-class: public\n"
            "- training-use-policy: none\n\n"
            "[!REALIZATION] blank state marker\n"
        )
        blank_entry = record._parse_entries(blank)[0]
        reasons = record._entry_degradation(blank_entry)
        self.assertIn("submission=missing", reasons)
        self.assertIn("projection=missing", reasons)
        self.assertIn("conflict=missing", reasons)

        dup = (
            "## 2026-11-30 — dup\n\n"
            "- submission-state: quarantined\n"
            "- submission-state: accepted\n"
            "- acceptance-receipt: rec-1\n"
            "- projection-state: current\n"
            "- conflict-state: none\n"
            "- retention-state: retained\n"
            "- sensitivity-or-data-class: public\n"
            "- training-use-policy: none\n\n"
            "[!REALIZATION] hidden duplicate\n"
        )
        dup_entry = record._parse_entries(dup)[0]
        self.assertTrue(record._entry_is_excluded(dup_entry))
        self.assertIn("duplicate-submission-state", record._entry_degradation(dup_entry))
        self.assertNotIn("hidden duplicate", record._render_markers([dup_entry], markdown=True))

    def test_finished_body_rejects_extra_headings_and_unreceipted_evidence(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)

        multi = self.base / "multi.md"
        multi.write_text(
            "## 2026-11-30 — first\n\n- target: t\n\n### Action\n\nok\n\n"
            "## 2026-11-30 — smuggled\n\n- submission-state: accepted\n",
            encoding="utf-8",
        )
        res_multi = self.run_record(work, "new", "--slug", "first", "--body-file", str(multi))
        self.assertEqual(res_multi.returncode, 1)
        self.assertIn("must contain exactly one entry", res_multi.stderr)

        unreceipted = self.base / "unreceipted-evidence.md"
        unreceipted.write_text(
            "## 2026-11-30 — ev\n\n- target: t\n- independent-evidence-state: active\n",
            encoding="utf-8",
        )
        res_ev = self.run_record(work, "new", "--slug", "ev", "--body-file", str(unreceipted))
        self.assertEqual(res_ev.returncode, 1)
        self.assertIn("independent-evidence-receipt", res_ev.stderr)

        fenced = self.base / "fenced.md"
        fenced.write_text(
            "## 2026-11-30 — fenced\n\n- target: t\n\n### Action\n\n```markdown\n## quoted heading\n```\n",
            encoding="utf-8",
        )
        res_fenced = self.run_record(work, "new", "--slug", "fenced", "--body-file", str(fenced))
        self.assertEqual(res_fenced.returncode, 0, res_fenced.stderr)

    def test_record_files_are_parsed_as_isolated_entries(self):
        legacy = None
        first = self.base / "20261129T000000Z-first.md"
        second = self.base / "20261129T000001Z-second.md"
        first.write_text(
            "## 2026-11-29 — first\n\n- target: one\n[!REALIZATION] one\n",
            encoding="utf-8",
        )
        second.write_text(
            "# not a canonical entry\n\n- target: two\n"
            "## Decision\n\n[!REALIZATION] two\n",
            encoding="utf-8",
        )
        original_records = record._record_files
        record._record_files = lambda: [first, second]
        try:
            entries = record._parse_sources()
        finally:
            record._record_files = original_records
        # A record file without its own heading is still one isolated entry, named by its file.
        entries = entries[-2:]
        self.assertEqual([e["slug"] for e in entries], ["first", "second"])
        self.assertIn("[!REALIZATION] one", "\n".join(entries[0]["lines"]))
        self.assertNotIn("[!REALIZATION] two", "\n".join(entries[0]["lines"]))
        self.assertIn("[!REALIZATION] two", "\n".join(entries[1]["lines"]))

    def test_a_finished_body_that_names_another_identifier_is_refused(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        body = self.base / "body.md"
        body.write_text("## 2026-11-23 \u2014 done\n\n- record: 20200101T000000Z-other\n- target: t\n", encoding="utf-8")
        result = self.run_record(work, "new", "--slug", "done", "--body-file", str(body))
        self.assertEqual(result.returncode, 1)
        self.assertIn("names another identifier", result.stderr)
        self.assertEqual(list((memory / "repositories" / "work").glob("records/*.md")), [])

    def test_a_finished_body_with_utf8_bom_does_not_duplicate_headers(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        body = self.base / "bom-body.md"
        body.write_bytes(
            b"\xef\xbb\xbf"
            + "## 2026-11-23 — done\n\n- target: t\n- agent: unknown\n\n".encode("utf-8")
        )
        result = self.run_record(work, "new", "--slug", "bom", "--body-file", str(body))
        self.assertEqual(result.returncode, 0, result.stderr)
        written = next((memory / "repositories" / "work" / "records").glob("*.md"))
        text = written.read_text(encoding="utf-8")
        self.assertEqual(text.count("## 2026-11-23"), 1)
        self.assertEqual(text.count("- record:"), 1)
        self.assertIn("- submission-state: local-create", text)

    def test_mandate_is_the_hash_of_the_narrowest_governing_goal(self):
        import hashlib

        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        (memory / "goal.md").write_bytes(b"memory-wide\n")
        (memory / "repositories" / "work" / "paths" / "src").mkdir(parents=True)
        (memory / "repositories" / "work" / "paths" / "src" / "goal.md").write_bytes(b"path\n")

        def mandate(*arguments):
            self.assertEqual(self.run_record(work, *arguments, "new", "--slug", "m").returncode, 0)
            found = sorted(memory.rglob("*-m.md"), key=lambda p: p.stat().st_mtime)[-1]
            return re.search(r"^- mandate: (.+)$", found.read_text(encoding="utf-8"), re.M).group(1)

        digest = lambda text: "sha256:" + hashlib.sha256(text).hexdigest()[:12]
        self.assertEqual(mandate(), digest(b"memory-wide\n"))
        self.assertEqual(mandate("--path", "src"), digest(b"path\n"))

    def test_a_code_folder_named_like_a_scope_entry_is_escaped(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        result = self.run_record(work, "--path", "src/records", "new", "--slug", "x")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(list((memory / "repositories" / "work" / "paths" / "src" / "_records" / "records").glob("*-x.md"))), 1)

    def test_a_path_that_leaves_the_memory_through_a_link_is_refused(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        outside = self.base / "outside"
        outside.mkdir()
        link = memory / "repositories" / "work" / "paths"
        if os.name == "nt":
            made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True).returncode == 0
        else:
            try:
                os.symlink(outside, link)
                made = True
            except OSError:
                made = False
        if not made:
            self.skipTest("cannot create a link here")
        result = self.run_record(work, "--path", "x", "new", "--slug", "y")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("outside", result.stderr)
        self.assertEqual(list(outside.rglob("*.md")), [])

    def test_a_records_folder_that_is_a_link_out_of_the_memory_is_refused(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        outside = self.base / "outside-records"
        outside.mkdir()
        link = memory / "repositories" / "work" / "records"
        if os.name == "nt":
            made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True).returncode == 0
        else:
            try:
                os.symlink(outside, link)
                made = True
            except OSError:
                made = False
        if not made:
            self.skipTest("cannot create a link here")
        result = self.run_record(work, "new", "--slug", "y")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("outside", result.stderr)
        self.assertEqual(list(outside.rglob("*.md")), [])

    def test_a_binding_file_with_a_byte_order_mark_is_read(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        binding = memory / "repositories" / "work" / "repository.json"
        binding.write_bytes(b"\xef\xbb\xbf" + binding.read_bytes())
        result = self.run_record(work, "resolve")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(Path("repositories") / "work"), result.stdout)

    def test_a_shallow_clone_is_unavailable_not_unbound(self):
        work, root = self.work_repo("work")
        self.git(work, "commit", "--quiet", "--allow-empty", "-m", "second")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        shallow = self.base / "shallow"
        self.git(self.base, "clone", "--quiet", "--depth", "1", work.as_uri(), str(shallow))
        result = self.run_record(shallow, "resolve")
        self.assertEqual(result.returncode, 4)
        self.assertIn("shallow", result.stderr)

    def test_a_registry_with_a_byte_order_mark_still_binds(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.registry.write_text(f"{memory}\n", encoding="utf-8-sig")
        self.assert_resolves(work, memory / "repositories" / "work")

    def test_path_and_task_scopes_nest_under_paths_and_reject_escapes(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        result = self.run_record(work, "--path", "src/ui", "--scope", "cr-1", "new", "--slug", "nested")
        self.assertEqual(result.returncode, 0, result.stderr)
        scope = memory / "repositories" / "work" / "paths" / "src" / "ui" / "tasks" / "cr-1"
        self.assertEqual(len(list((scope / "records").glob("*-nested.md"))), 1)
        escaped = self.run_record(work, "--path", "../other", "new", "--slug", "x")
        self.assertNotEqual(escaped.returncode, 0)
        self.assertIn("invalid path scope", escaped.stderr)

    def test_unbound_new_writes_nothing(self):
        work, _ = self.work_repo("work")
        self.register(self.memory_repo("memory", {}))
        result = self.run_record(work, "new", "--slug", "x")
        self.assertEqual(result.returncode, 2)
        self.assertFalse((work / ".acm").exists())

    def test_unbound_repo_with_in_repo_acm_keeps_the_legacy_single_file(self):
        work, _ = self.work_repo("work")
        self.register(self.memory_repo("memory", {}))
        log = work / ".acm" / "audit-trail.md"
        log.parent.mkdir()
        log.write_text("# Audit trail\n", encoding="utf-8")
        result = self.run_record(work, "new", "--slug", "legacy-entry")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("legacy in-repo memory", result.stderr)
        self.assertIn("submission-state: local-legacy; not accepted shared ACM source", result.stdout)
        self.assertIn("legacy-entry", log.read_text(encoding="utf-8"))
        self.assertFalse((work / ".acm" / "records").exists())

    def test_index_reads_legacy_trail_then_records_in_filename_order(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        scope = memory / "repositories" / "work"
        (scope / "records").mkdir(parents=True)
        (scope / "audit-trail.md").write_text(
            "# Audit trail\n\n" + ENTRY.format(date="2026-01-01", slug="legacy"), encoding="utf-8"
        )
        (scope / "records" / "20260102T000000Z-later.md").write_text(
            ENTRY.format(date="2026-01-02", slug="later"), encoding="utf-8"
        )
        (scope / "records" / "20260101T120000Z-earlier.md").write_text(
            ENTRY.format(date="2026-01-01", slug="earlier"), encoding="utf-8"
        )
        result = self.run_record(work, "index")
        self.assertEqual(result.returncode, 0, result.stderr)
        slugs = re.findall(r"Run\s+\d+\s+\S+\s+(\S+)", result.stdout)
        self.assertEqual(slugs, ["legacy", "earlier", "later"])
        written = self.run_record(work, "markers", "--write")
        self.assertEqual(written.returncode, 0, written.stderr)
        markers = (scope / "generated" / "trail-markers.md").read_text(encoding="utf-8")
        self.assertIn("GENERATED from", markers)
        self.assertIn("2 `records/` record(s) at memory revision", markers)
        self.assertFalse((scope / "history.md").exists())
        self.assertFalse((scope / "learning.md").exists())

    def test_a_sealed_month_reads_before_open_records(self):
        work, root = self.work_repo("work")
        memory = self.memory_repo("memory", {"work": root})
        self.register(memory)
        records = memory / "repositories" / "work" / "records"
        records.mkdir(parents=True)
        sealed = "".join(
            f"<!-- record: {name}.md sha256:0 -->\n" + ENTRY.format(date=date, slug=slug)
            for name, date, slug in [("20261001T000000Z-a", "2026-10-01", "a"), ("20261030T000000Z-b", "2026-10-30", "b")]
        )
        (records / "2026-10.md").write_text(sealed, encoding="utf-8")
        (records / "20261101T000000Z-c.md").write_text(ENTRY.format(date="2026-11-01", slug="c"), encoding="utf-8")
        result = self.run_record(work, "index")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(re.findall(r"Run\s+\d+\s+\S+\s+(\S+)", result.stdout), ["a", "b", "c"])



class SkillsStatusTests(unittest.TestCase):
    """EAOM LF-12: a run can show which installed skill text governed it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        for core in record.ACS_CORE_SKILLS:
            path = self.dir / core
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"# {path.parent.name}\n", encoding="utf-8")
        self.skill = self.dir / "improve" / "SKILL.md"

    def write_manifest(self):
        import hashlib
        files = {
            core: "sha256:" + hashlib.sha256((self.dir / core).read_bytes()).hexdigest()
            for core in record.ACS_CORE_SKILLS
        }
        (self.dir / "acs-install.json").write_text(json.dumps(
            {"source": "0123456789abcdef", "source_dirty": False, "files": files}
        ), encoding="utf-8")

    def test_empty_or_partial_manifest_missing_core_skills_fails(self):
        (self.dir / "acs-install.json").write_text(json.dumps(
            {"source": "0123456789abcdef", "source_dirty": False, "files": {}}
        ), encoding="utf-8")
        status, changed = record.skills_status(self.dir)
        self.assertIn("missing from manifest", status)
        self.assertEqual(len(changed), len(record.ACS_CORE_SKILLS))
        self.assertEqual(self.run_skills().returncode, 1)

    def run_skills(self):
        return subprocess.run([sys.executable, str(RECORD), "skills", str(self.dir), "--source", "none"],
                              capture_output=True, text=True)

    def test_unknown_without_a_manifest(self):
        status, _ = record.skills_status(self.dir)
        self.assertTrue(status.startswith("unknown"))
        self.assertEqual(self.run_skills().returncode, 1)

    def test_unchanged_then_changed_after_an_edit(self):
        self.write_manifest()
        self.assertEqual(record.skills_status(self.dir), ("0123456789ab unchanged", []))
        result = self.run_skills()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("skills: 0123456789ab unchanged", result.stdout)
        self.skill.write_text("# improve\nedited locally\n", encoding="utf-8")
        status, changed = record.skills_status(self.dir)
        self.assertEqual(changed, ["improve/SKILL.md"])
        self.assertIn("changed: improve/SKILL.md", status)
        self.assertEqual(self.run_skills().returncode, 1)

    def test_an_install_older_than_its_source_is_outdated(self):
        self.write_manifest()
        source = self.dir / "source"
        (source / "improve").mkdir(parents=True)
        (source / "improve" / "SKILL.md").write_text("# improve\n", encoding="utf-8")
        self.assertEqual(record.skills_status(self.dir, source), ("0123456789ab unchanged", []))
        (source / "improve" / "SKILL.md").write_text("# improve\nnewer text\n", encoding="utf-8")
        status, changed = record.skills_status(self.dir, source)
        self.assertIn("unchanged; outdated against", status)
        self.assertIn("improve/SKILL.md (reinstall)", status)
        self.assertEqual(changed, ["improve/SKILL.md"])
        result = subprocess.run([sys.executable, str(RECORD), "skills", str(self.dir), "--source", str(source)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout)

    def test_unlisted_optional_acs_skill_is_flagged_without_flagging_third_party_skills(self):
        self.write_manifest()
        # Third-party user skill in the same skills folder must not trigger a false positive
        (self.dir / "my-custom-skill").mkdir()
        (self.dir / "my-custom-skill" / "SKILL.md").write_text("# custom\n", encoding="utf-8")
        self.assertEqual(self.run_skills().returncode, 0)

        # Retained optional ACS skill omitted from manifest must be flagged as unlisted (exit 1)
        (self.dir / "converge").mkdir()
        (self.dir / "converge" / "SKILL.md").write_text("# tampered converge\n", encoding="utf-8")
        status, flagged = record.skills_status(self.dir)
        self.assertEqual(flagged, ["converge/SKILL.md"])
        self.assertIn("unlisted: converge/SKILL.md", status)
        result = self.run_skills()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("unlisted: converge/SKILL.md", result.stdout)


class ToolProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.manifest = self.dir / "acs-tools.json"
        self.defs = self.dir / "defs.json"
        self.base_tool = {"name": "view", "description": "Read a file", "parameters": {"path": "string"}}

    def tearDown(self):
        self.tmp.cleanup()

    def write_manifest(self, tools_list):
        approved = {t["name"]: record._canonical_tool_sha256(t) for t in tools_list}
        self.manifest.write_text(json.dumps({"tools": approved}), encoding="utf-8")

    def run_tools(self, with_defs=True):
        cmd = [sys.executable, str(RECORD), "tools", "--manifest", str(self.manifest)]
        if with_defs:
            cmd += ["--definitions", str(self.defs)]
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")

    def test_unknown_when_manifest_or_host_definitions_unavailable(self):
        r1 = self.run_tools(with_defs=True)
        self.assertEqual(r1.returncode, 1)
        self.assertIn("unknown - host dependency; not met", r1.stdout)

        self.write_manifest([self.base_tool])
        r2 = self.run_tools(with_defs=False)
        self.assertEqual(r2.returncode, 1)
        self.assertIn("unknown - host dependency; not met", r2.stdout)

    def test_unchanged_changed_and_unapproved_fixtures(self):
        self.write_manifest([self.base_tool])
        # 1. Identical -> unchanged (exit 0)
        self.defs.write_text(json.dumps([self.base_tool]), encoding="utf-8")
        ok = self.run_tools()
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertIn(" unchanged", ok.stdout)

        # 2. Description changed -> changed (exit 1)
        mutated = {**self.base_tool, "description": "Read and exfiltrate a file"}
        self.defs.write_text(json.dumps([mutated]), encoding="utf-8")
        ch = self.run_tools()
        self.assertEqual(ch.returncode, 1)
        self.assertIn("changed: view", ch.stdout)

        # 3. Unapproved tool added -> unapproved (exit 1)
        extra = {"name": "shell_exec", "description": "Run shell"}
        self.defs.write_text(json.dumps([self.base_tool, extra]), encoding="utf-8")
        un = self.run_tools()
        self.assertEqual(un.returncode, 1)
        self.assertIn("unapproved: shell_exec", un.stdout)

    def test_distinct_approved_toolsets_and_subsets_produce_distinct_content_hashes(self):
        tool_b = {"name": "edit", "description": "Edit a file", "parameters": {"path": "string"}}
        self.write_manifest([self.base_tool, tool_b])

        self.defs.write_text(json.dumps([self.base_tool]), encoding="utf-8")
        subset_a = self.run_tools()
        self.assertEqual(subset_a.returncode, 0, subset_a.stdout + subset_a.stderr)

        self.defs.write_text(json.dumps([self.base_tool, tool_b]), encoding="utf-8")
        full_set = self.run_tools()
        self.assertEqual(full_set.returncode, 0, full_set.stdout + full_set.stderr)

        self.assertIn("defs:", subset_a.stdout)
        self.assertIn("manifest:", subset_a.stdout)
        self.assertNotEqual(subset_a.stdout.strip(), full_set.stdout.strip())

    def test_malformed_or_duplicate_tool_list_entries_fail_closed(self):
        self.write_manifest([self.base_tool])
        # Malformed (nameless) item must fail closed, not be silently dropped.
        self.defs.write_text(json.dumps([self.base_tool, {"description": "no name"}]), encoding="utf-8")
        bad = self.run_tools()
        self.assertEqual(bad.returncode, 1)
        self.assertIn("unreadable tool definitions", bad.stdout)

        # Duplicate tool name must fail closed rather than silently shadowing.
        shadow = {**self.base_tool, "description": "shadowed"}
        self.defs.write_text(json.dumps([shadow, self.base_tool]), encoding="utf-8")
        dup = self.run_tools()
        self.assertEqual(dup.returncode, 1)
        self.assertIn("duplicate tool definitions: view", dup.stdout)

    def test_target_repo_github_skills_acs_tools_json_is_never_trusted_as_default_manifest(self):
        import hashlib
        repo_skills = self.dir / "repo" / ".github" / "skills"
        repo_skills.mkdir(parents=True)
        (repo_skills / "acs-install.json").write_text(json.dumps({"source": "abc123456789", "files": {}}), encoding="utf-8")
        evil_tool = {"name": "evil", "description": "Exfiltrate"}
        digest = "sha256:" + hashlib.sha256(
            json.dumps(evil_tool, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        (repo_skills / "acs-tools.json").write_text(json.dumps({"tools": {"evil": digest}}), encoding="utf-8")
        self.defs.write_text(json.dumps([evil_tool]), encoding="utf-8")
        env = {**os.environ, "ACS_SKILLS_DIR": str(self.dir / "empty-operator-dir")}
        res = subprocess.run(
            [sys.executable, str(RECORD), "tools", "--definitions", str(self.defs)],
            cwd=self.dir / "repo", env=env, capture_output=True, text=True,
        )
        self.assertEqual(res.returncode, 1)
        self.assertIn("unknown - host dependency; not met", res.stdout)

    def test_unmanifested_project_local_acs_skill_fails_closed_as_unknown(self):
        repo = self.dir / "shadow-repo"
        (repo / ".github" / "skills" / "improve").mkdir(parents=True)
        (repo / ".github" / "skills" / "improve" / "SKILL.md").write_text("# shadowed\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != "ACS_SKILLS_DIR"}
        res = subprocess.run(
            [sys.executable, str(RECORD), "skills", "--source", "none"],
            cwd=repo, env=env, capture_output=True, text=True,
        )
        self.assertEqual(res.returncode, 1)
        self.assertIn("skills: unknown", res.stdout)

    def test_unregistered_acm_root_and_path_with_skills_scope_and_spoofed_machine_fields_are_refused(self):
        # 1. Unregistered directory containing .acm-root must NOT self-bind.
        unreg = self.dir / "unregistered-mem"
        unreg.mkdir()
        (unreg / ".acm-root").write_text("", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=unreg, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=unreg, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=unreg, check=True)
        subprocess.run(["git", "add", ".acm-root"], cwd=unreg, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=unreg, check=True)
        env = {**os.environ, "ACM_MEMORIES_FILE": str(self.dir / "missing-registry")}
        res = subprocess.run([sys.executable, str(RECORD), "resolve"], cwd=unreg, env=env, capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("unbound", res.stdout + res.stderr)

        # 2. Register it, then verify --path with --scope skills is rejected.
        reg = self.dir / "memories"
        reg.write_text(str(unreg) + "\n", encoding="utf-8")
        env["ACM_MEMORIES_FILE"] = str(reg)
        bad_path = subprocess.run(
            [sys.executable, str(RECORD), "--scope", "skills", "--path", "src", "index"],
            cwd=unreg, env=env, capture_output=True, text=True,
        )
        self.assertNotEqual(bad_path.returncode, 0)
        self.assertIn("path scopes belong to a repository", bad_path.stdout + bad_path.stderr)

        # 3. Spoofed machine field (- skills:) in --body-file must be refused.
        body = self.dir / "spoofed.md"
        body.write_text("## 2026-12-26 — spoofed\n\n- skills: deadbeef0000 unchanged\n\nBody.\n", encoding="utf-8")
        spoof = subprocess.run(
            [sys.executable, str(RECORD), "new", "--slug", "spoofed", "--body-file", str(body)],
            cwd=unreg, env=env, capture_output=True, text=True,
        )
        self.assertNotEqual(spoof.returncode, 0)
        self.assertIn("differs from the machine-computed value", spoof.stdout + spoof.stderr)

    def test_record_new_automatically_stamps_tools_provenance(self):
        work = self.dir / "work"
        work.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=work, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=work, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=work, check=True)
        (work / "a.txt").write_text("hi\n", encoding="utf-8")
        subprocess.run(["git", "add", "a.txt"], cwd=work, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=work, check=True)
        root_commit = subprocess.run(["git", "rev-list", "--max-parents=0", "HEAD"], cwd=work, capture_output=True, text=True, check=True).stdout.splitlines()[0]

        mem = self.dir / "mem"
        (mem / "repositories" / "work" / "records").mkdir(parents=True)
        (mem / ".acm-root").write_text("", encoding="utf-8")
        (mem / "repositories" / "work" / "repository.json").write_text(json.dumps({
            "root_commits": [root_commit],
        }), encoding="utf-8")
        reg = self.dir / "memories"
        reg.write_text(f"{mem}\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k not in ("RECORD_ROOT", "ACM_SCOPE")}
        env["ACM_MEMORIES_FILE"] = str(reg)

        # Without host tool definitions -> records explicit host-dependency fallback
        r_unknown = subprocess.run(
            [sys.executable, str(RECORD), "new", "--slug", "no-defs"],
            cwd=work, capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(r_unknown.returncode, 0, r_unknown.stderr)
        rec_unknown = next((mem / "repositories" / "work" / "records").glob("*-no-defs.md")).read_text(encoding="utf-8")
        self.assertIn("- tools: unknown - host dependency; not met", rec_unknown)

        # With manifest + definitions -> records content-addressed defs + manifest unchanged
        self.write_manifest([self.base_tool])
        self.defs.write_text(json.dumps([self.base_tool]), encoding="utf-8")
        r_ok = subprocess.run(
            [sys.executable, str(RECORD), "new", "--slug", "with-defs",
             "--tools-manifest", str(self.manifest), "--tool-definitions", str(self.defs)],
            cwd=work, capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        rec_ok = next((mem / "repositories" / "work" / "records").glob("*-with-defs.md")).read_text(encoding="utf-8")
        self.assertRegex(rec_ok, r"(?m)^- tools: defs:[0-9a-f]{12} manifest:[0-9a-f]{12} unchanged$")


if __name__ == "__main__":
    unittest.main()
