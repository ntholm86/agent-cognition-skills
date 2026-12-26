import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SKILLS = ("intent", "goal", "improve", "record", "learn")
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
GIT = shutil.which("git")
GIT_EXEC = Path(subprocess.check_output([GIT, "--exec-path"], text=True).strip()) if GIT else None
GIT_SHELL = GIT_EXEC.parents[2] / "usr" / "bin" / "sh.exe" if GIT_EXEC else None
BASH = (str(GIT_SHELL) if os.name == "nt" and GIT_SHELL and GIT_SHELL.is_file()
        else shutil.which("bash") if os.name != "nt" else None)


class SkillInstallerCases:
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="pea-skills-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "source bundle"
        self.source.mkdir()
        self.target = self.root / "installed skills"
        for filename in ("install.sh", "install.ps1"):
            shutil.copyfile(ROOT / filename, self.source / filename)
        for skill in SKILLS:
            self.add_skill(skill)

    def add_skill(self, skill):
        directory = self.source / skill
        directory.mkdir()
        (directory / "SKILL.md").write_text(f"# {skill}\n", encoding="utf-8")

    def install(self, research=False):
        environment = os.environ.copy()
        if os.name == "nt" and BASH:
            environment["PATH"] = str(Path(BASH).parent) + os.pathsep + environment.get("PATH", "")
        return subprocess.run(self.command(research), cwd=self.root, env=environment,
                              capture_output=True, text=True)

    def snapshot(self):
        return {path.relative_to(self.target).as_posix(): path.read_bytes()
                for path in self.target.rglob("*") if path.is_file()}

    def assert_success(self, research=False):
        result = self.install(research)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        expected = SKILLS + (("probe",) if research else ())
        for skill in expected:
            self.assertEqual((self.target / skill / "SKILL.md").read_bytes(),
                             (self.source / skill / "SKILL.md").read_bytes())
        self.assertIn("Installed Agent Cognition Skills", result.stdout)
        manifest = json.loads((self.target / "acs-install.json").read_text(encoding="utf-8-sig"))
        listed = set(manifest["files"])
        self.assertEqual({f"{skill}/SKILL.md" for skill in expected},
                         {name for name in listed if name != "PRINCIPLES.md"})
        for name, digest in manifest["files"].items():
            self.assertEqual(digest, "sha256:" + hashlib.sha256((self.target / name).read_bytes()).hexdigest())

    def test_complete_operational_bundle_without_optional_files(self):
        self.assert_success()
        self.assertFalse((self.target / "probe").exists())
        self.assertFalse((self.target / "PRINCIPLES.md").exists())

    def test_research_bundle_and_optional_principles(self):
        self.add_skill("probe")
        principles = self.source / "PRINCIPLES.md"
        principles.write_text("# Principles\n", encoding="utf-8")
        self.assert_success(research=True)
        self.assertEqual((self.target / "PRINCIPLES.md").read_bytes(), principles.read_bytes())

    def test_a_stale_installed_trail_skill_is_removed_but_other_folders_are_kept(self):
        stale = self.target / "trail"
        stale.mkdir(parents=True)
        (stale / "SKILL.md").write_text("---\nname: trail\n---\n", encoding="utf-8")
        unrelated = self.target / "trail-notes"
        unrelated.mkdir()
        (unrelated / "SKILL.md").write_text("---\nname: trail-notes\n---\n", encoding="utf-8")
        self.assert_success()
        self.assertFalse(stale.exists())
        self.assertTrue((unrelated / "SKILL.md").is_file())

    def test_a_stale_installed_orient_skill_is_removed_but_other_folders_are_kept(self):
        stale = self.target / "orient"
        stale.mkdir(parents=True)
        (stale / "SKILL.md").write_text("---\nname: orient\n---\n", encoding="utf-8")
        unrelated = self.target / "orient-notes"
        unrelated.mkdir()
        (unrelated / "SKILL.md").write_text("---\nname: orient-notes\n---\n", encoding="utf-8")
        self.assert_success()
        self.assertFalse(stale.exists())
        self.assertTrue((unrelated / "SKILL.md").is_file())

    def test_an_unrelated_folder_named_orient_is_kept(self):
        other = self.target / "orient"
        other.mkdir(parents=True)
        (other / "SKILL.md").write_text("---\nname: my-own-orient\n---\n", encoding="utf-8")
        self.assert_success()
        self.assertTrue((other / "SKILL.md").is_file())

    def test_an_unrelated_folder_named_trail_is_kept(self):
        other = self.target / "trail"
        other.mkdir(parents=True)
        (other / "SKILL.md").write_text("---\nname: my-own-trail\n---\n", encoding="utf-8")
        self.assert_success()
        self.assertTrue((other / "SKILL.md").is_file())
    def test_each_missing_operational_skill_leaves_goal_absent(self):
        for skill in SKILLS:
            with self.subTest(skill=skill):
                original = self.source / skill / "SKILL.md"
                hidden = original.with_suffix(".missing")
                original.rename(hidden)
                try:
                    result = self.install()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("missing required skill file", (result.stdout + result.stderr).lower())
                    self.assertFalse(self.target.exists())
                    self.assertNotIn("Installed Agent Cognition Skills", result.stdout)
                finally:
                    hidden.rename(original)

    def test_missing_research_skill_preserves_existing_goal(self):
        self.assert_success()
        before = self.snapshot()
        (self.source / "intent" / "SKILL.md").write_text("changed source\n", encoding="utf-8")
        result = self.install(research=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("probe", result.stdout + result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_directory_in_place_of_skill_is_rejected(self):
        invalid = self.source / "learn" / "SKILL.md"
        invalid.unlink()
        invalid.mkdir()
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.target.exists())


@unittest.skipUnless(POWERSHELL, "PowerShell required")
class PowerShellSkillInstallerTests(SkillInstallerCases, unittest.TestCase):
    def command(self, research):
        return [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-File", str(self.source / "install.ps1"), "-Target", str(self.target)] + (
                    ["-Research"] if research else [])

    def test_optional_converge_skill_installed_only_when_requested(self):
        self.add_skill("converge")
        # Default install omits converge
        self.assert_success()
        self.assertFalse((self.target / "converge" / "SKILL.md").exists())
        # Explicit -Converge installs converge and records it in acs-install.json
        result = subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(self.source / "install.ps1"), "-Target", str(self.target), "-Converge"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)
        self.assertTrue((self.target / "converge" / "SKILL.md").is_file())
        manifest = json.loads((self.target / "acs-install.json").read_text(encoding="utf-8-sig"))
        self.assertIn("converge/SKILL.md", manifest["files"])


@unittest.skipUnless(BASH, "Bash required")
class BashSkillInstallerTests(SkillInstallerCases, unittest.TestCase):
    def command(self, research):
        return [BASH, (self.source / "install.sh").as_posix(), self.target.as_posix()] + (
            ["--research"] if research else [])

    def test_optional_converge_skill_installed_only_when_requested(self):
        self.add_skill("converge")
        # Default install omits converge
        self.assert_success()
        self.assertFalse((self.target / "converge" / "SKILL.md").exists())
        # Explicit --converge installs converge and records it in acs-install.json
        environment = os.environ.copy()
        if os.name == "nt" and BASH:
            environment["PATH"] = str(Path(BASH).parent) + os.pathsep + environment.get("PATH", "")
        result = subprocess.run(
            [BASH, (self.source / "install.sh").as_posix(), self.target.as_posix(), "--converge"],
            env=environment, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)
        self.assertTrue((self.target / "converge" / "SKILL.md").is_file())
        manifest = json.loads((self.target / "acs-install.json").read_text(encoding="utf-8-sig"))
        self.assertIn("converge/SKILL.md", manifest["files"])

    def test_fails_closed_when_no_sha256_tool_available(self):
        # Provide a PATH containing no hash tool and verify install.sh refuses to write empty sha256:
        empty_bin = self.source.parent / "empty-bin"
        empty_bin.mkdir(exist_ok=True)
        result = subprocess.run(
            [BASH, "-c", f'PATH="{empty_bin.as_posix()}" "{BASH}" "{(self.source / "install.sh").as_posix()}" "{self.target.as_posix()}"'],
            capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(result.returncode, 0, msg=result.stdout + result.stderr)
        self.assertFalse((self.target / "acs-install.json").exists())


if __name__ == "__main__":
    unittest.main()