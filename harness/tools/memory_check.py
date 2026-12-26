#!/usr/bin/env python3
"""memory_check.py: check a memory repository against the reference layout and mandate rules.

Usage
  python harness/tools/memory_check.py <memory-root> [--history]

With `--history` (a git memory repository), also fail for each accepted record that a commit modified,
deleted or renamed (R-05: accepted records are create-only). A later record that names the commit in an
`- overrides: <commit>[, <commit>]` line acknowledges it, which is how an administrative override is recorded.
This detects after the fact; it does not prevent a writer who can rewrite the repository. `--history` also
warns for each record named for a time more than five minutes after the commit that first added it: that
time is impossible, so the record's stated time cannot be trusted and it should be ordered by history.

Failures (exit code 1):
  - the memory root has no `.acm-root` marker;
  - a hidden `.acm/` folder inside the memory (a scope is a folder, not a hidden folder);
  - a retired file name in a scope (`orientation.md`, `history.md`, `learning-archive.md`, `destination.md`, `mission.md`: now `learning.md` and `goal.md`);
  - a `goal.md` whose `<!-- current-goal: complete -->` and `<!-- goal-history -->`
    lines are not both present and in that order, or whose current mandate has no (or an empty) `## Human gate`
    section (the Goal skill: a goal that does not state its human gate is incomplete);
  - a `repositories/<id>/repository.json` that is not valid, whose `id` differs from its folder, whose
    `root_commits` are not a non-empty list of 40-hex commits, or that shares a root commit with another
    binding (an ambiguous binding);
  - a file in `records/` whose name is not `<yyyyMMddTHHmmssZ>-<slug>.md`, or whose `- record:` line
    differs from its file name, or whose `- format:` line names a format this tool does not know (a record
    without a `format` line is format 1; a record file may omit its `## <date> — <slug>` heading, which its
    name supplies);
  - a symbolic link anywhere in the memory (a link can leave the memory or hide a scope: R-15).
Warnings (do not fail): an ordinary record without the attribution fields of R-16 (record, time, scope,
agent, authority, session, mandate), a record that still holds an unfilled `TODO` template placeholder, a
`learning.md` that is not labelled a derived view or whose named source record is older than a newer record of
its scope (R-19: a stale view is not used), and a tracked file under a `generated/` folder (disposable reading
aids are not committed).
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

RETIRED = ("orientation.md", "history.md", "learning-archive.md", "destination.md", "mission.md")
STRUCTURAL = {"records", "tasks", "evidence", "generated"}
SCOPE_FILES = ("goal.md", "learning.md", "audit-trail.md")
KNOWN_FORMATS = {"1"}
RECORD_NAME = re.compile(r"^\d{8}T\d{6}Z-[a-z0-9][a-z0-9-]*\.md$")
FIELD = re.compile(r"^-\s+([a-z-]+):\s*(.*)$", re.M)
ATTRIBUTION = ("record", "time", "scope", "agent", "authority", "session", "mandate")
# Who did the work must be plain; it never changes a record's standing (ACM R-03, R-16).
ACTOR_MODES = {"human-guided", "autonomous"}
STATE_FIELDS = (
    "sensitivity-or-data-class",
    "retention-state",
    "retention-policy-revision",
    "training-use-policy",
    "provenance",
    "source-or-derivation",
    "conflict-state",
    "projection-state",
    "submission-state",
    "acceptance-receipt",
    "independent-evidence-state",
    "independent-evidence-receipt",
)
# A marker is a line holding only the marker (ACM reference-layout examples); a mention in prose is not one.
OPEN = re.compile(r"^[ \t]*<!-- current-goal: complete -->[ \t]*$", re.M)
CLOSE = re.compile(r"^[ \t]*<!-- goal-history -->[ \t]*$", re.M)


def _load_record_tool():
    if "record_tool" in sys.modules:
        return sys.modules["record_tool"]
    spec = importlib.util.spec_from_file_location(
        "record_tool", Path(__file__).resolve().with_name("record.py")
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["record_tool"] = module
    spec.loader.exec_module(module)
    return module


RECORD_TOOL = _load_record_tool()


def is_scope(path: Path) -> bool:
    return path.is_dir() and (
        any((path / name).is_file() for name in SCOPE_FILES)
        or any((path / name).exists() for name in RETIRED)
        or (path / "records").is_dir()
    )


def scopes(root: Path) -> list[Path]:
    found: list[Path] = []

    def visit(scope: Path) -> None:
        found.append(scope)
        tasks = scope / "tasks"
        if tasks.is_dir():
            for task in sorted(tasks.iterdir()):
                if task.is_dir():
                    visit(task)
        paths = scope / "paths"
        if paths.is_dir():
            walk_paths(paths)

    def walk_paths(folder: Path) -> None:
        for child in sorted(folder.iterdir()):
            if not child.is_dir() or child.name in STRUCTURAL:
                continue
            if is_scope(child) or (child / "tasks").is_dir():
                visit(child)
            walk_paths(child)

    visit(root)
    skills = root / "skills"
    if skills.is_dir() and is_scope(skills):
        visit(skills)
    repositories = root / "repositories"
    if repositories.is_dir():
        for repo in sorted(repositories.iterdir()):
            if repo.is_dir():
                visit(repo)
    return found


def current_section(text: str) -> tuple[str | None, bool]:
    """(the bounded current section or None, whether the markers are well formed)."""
    opened = OPEN.search(text)
    closed = CLOSE.search(text, opened.end()) if opened else None
    if bool(opened) != bool(CLOSE.search(text)) or (opened and not closed):
        return None, False
    return (text[opened.end():closed.start()].strip() if opened and closed else None), True


def check_goal(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    bounded, well_formed = current_section(text)
    if not well_formed:
        return ["the current-goal and goal-history lines must both be present, in that order"]
    current = text if bounded is None else bounded
    gate = re.search(r"^## Human gate\s*$(.*?)(?=^## |\Z)", current, re.M | re.S)
    if not gate:
        return ["the current mandate has no '## Human gate' section"]
    if not gate.group(1).strip():
        return ["the '## Human gate' section is empty (a goal states where its human gate is)"]
    return []


def check_bindings(root: Path) -> list[str]:
    problems: list[str] = []
    seen: dict[str, str] = {}
    repositories = root / "repositories"
    if not repositories.is_dir():
        return problems
    for repo in sorted(p for p in repositories.iterdir() if p.is_dir()):
        binding = repo / "repository.json"
        if not binding.is_file():
            continue
        where = binding.relative_to(root).as_posix()
        try:
            data = json.loads(binding.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            problems.append(f"{where}: not valid JSON ({exc})")
            continue
        if data.get("id") != repo.name:
            problems.append(f"{where}: id {data.get('id')!r} differs from the folder name {repo.name!r}")
        commits = data.get("root_commits")
        if not isinstance(commits, list) or not commits or not all(isinstance(c, str) and re.fullmatch(r"[0-9a-f]{40}", c) for c in commits):
            problems.append(f"{where}: root_commits must be a non-empty list of 40-hex commits")
            continue
        for commit in commits:
            if commit in seen:
                problems.append(f"{where}: root commit {commit[:12]} is also bound by {seen[commit]} (ambiguous binding)")
            seen[commit] = where
    return problems


def check_records(scope: Path, root: Path) -> tuple[list[str], list[str]]:
    failures: list[str] = []
    warnings: list[str] = []
    records = scope / "records"
    if not records.is_dir():
        return failures, warnings
    for record in sorted(records.glob("*.md")):
        where = record.relative_to(root).as_posix()
        if not RECORD_NAME.match(record.name):
            failures.append(f"{where}: the name is not <yyyyMMddTHHmmssZ>-<slug>.md")
            continue
        text = RECORD_TOOL.record_file_text(record.name, record.read_text(encoding="utf-8", errors="replace"))
        entries = RECORD_TOOL.parse_entries(text)
        if not entries or not RECORD_TOOL.ENTRY_HEADING.match(entries[0]["lines"][0]):
            failures.append(f"{where}: a record must begin with one canonical dated entry heading")
            continue
        if len(entries) != 1:
            failures.append(f"{where}: a record file must contain only one entry heading")
            continue
        fields = {}
        header = text.split("\n###", 1)[0]
        for match in FIELD.finditer(header):
            if match.group(1) in fields:
                failures.append(f"{where}: duplicate metadata field '- {match.group(1)}:'")
            fields[match.group(1)] = match.group(2)
        if "record" in fields and fields["record"].strip() != record.stem:
            failures.append(f"{where}: '- record: {fields['record'].strip()}' differs from the file name")
        stamp = record.name[:15].replace("T", "")
        if "time" in fields:
            stated = fields["time"].strip()
            try:
                parsed = datetime.fromisoformat(stated.replace("Z", "+00:00"))
            except ValueError:
                parsed = None
            actual = (
                parsed.astimezone(timezone.utc).strftime("%Y%m%d%H%M%S")
                if parsed is not None and parsed.tzinfo is not None
                else re.sub(r"\D", "", stated)[:14]
            )
            if actual != stamp:
                failures.append(f"{where}: '- time: {stated}' differs from the time in the file name (LF-13)")
        if entries[0]["date"].replace("-", "") != record.name[:8]:
            failures.append(f"{where}: heading date '{entries[0]['date']}' differs from the date in the file name (LF-13)")
        if fields.get("format", "1").strip() not in KNOWN_FORMATS:
            failures.append(f"{where}: '- format: {fields['format'].strip()}' is not a record format this tool knows")
        mode = fields.get("actor-mode")
        if mode is not None and mode.strip() not in ACTOR_MODES:
            failures.append(f"{where}: '- actor-mode: {mode.strip()}' must be human-guided or autonomous")
        missing = [name for name in ATTRIBUTION if name not in fields]
        if missing:
            warnings.append(f"{where}: no {', '.join(missing)} (R-16 attribution)")
        missing_state = [name for name in STATE_FIELDS if name not in fields]
        if missing_state:
            warnings.append(f"{where}: no ACM state field(s): {', '.join(missing_state)}")
        submission = fields.get("submission-state", "").strip()
        receipt = fields.get("acceptance-receipt", "").strip()
        if submission == "accepted" and (
            not receipt
            or receipt in {"TODO", "unknown", "unknown/unavailable", "none"}
            or receipt.startswith("TODO ")
        ):
            failures.append(f"{where}: submission-state is accepted but no durable acceptance-receipt is present")
        evidence_state = fields.get("independent-evidence-state", "").strip()
        evidence_receipt = fields.get("independent-evidence-receipt", "").strip()
        if evidence_state in {"active", "receipt-backed"} and (
            not evidence_receipt
            or evidence_receipt in {"", "none", "TODO", "unknown", "unknown/unavailable"}
            or evidence_receipt.startswith("TODO ")
        ):
            failures.append(f"{where}: independent-evidence-state is active without a receipt")
        placeholder = RECORD_TOOL.unfilled_placeholder(entries[0])
        if placeholder is not None:
            field = re.match(r"^-\s+([a-z-]+):", placeholder.strip(), re.I)
            if field:
                warnings.append(f"{where}: unfilled stub field: {field.group(1)}")
            else:
                warnings.append(
                    f"{where}: unfilled template placeholder: {placeholder.strip()[:80]}"
                )
    return failures, warnings


def acknowledged_overrides(root: Path) -> set[str]:
    found: set[str] = set()
    tracked: set[Path] = set()
    try:
        tracked_output = subprocess.run(
            ["git", "-C", str(root), "ls-files"],
            capture_output=True, text=True, check=True,
        ).stdout
        tracked = {root / line for line in tracked_output.splitlines() if line}
    except (OSError, subprocess.CalledProcessError):
        pass
    for record in root.rglob("records/*.md"):
        if ".git" in record.relative_to(root).parts:
            continue
        if tracked and record not in tracked:
            continue
        text = record.read_text(encoding="utf-8", errors="replace")
        head = record.read_text(encoding="utf-8", errors="replace").split("\n###", 1)[0]
        fields = dict(FIELD.findall(head))
        if fields.get("submission-state", "").strip() in {"rejected", "quarantined"}:
            continue
        submission = fields.get("submission-state", "").strip()
        receipt = fields.get("acceptance-receipt", "").strip()
        if submission == "accepted" and (
            not receipt
            or receipt in {"unknown", "unknown/unavailable", "none", "TODO"}
            or receipt.startswith("TODO ")
        ):
            continue
        if text.count("[!DECISION]") == 0 and "outcome:" not in head:
            continue
        authority = fields.get("authority", "").strip().lower()
        if not authority or "operator" not in authority and "author" not in authority:
            continue
        for value in re.findall(r"^-\s+overrides:\s*(.*)$", head, re.M):
            found.update(c.lower() for c in re.findall(r"[0-9a-fA-F]{7,40}", value))
    return found


def history_failures(root: Path) -> list[str]:
    if not (root / ".git").exists():
        return ["--history: the memory is not a git repository, so no history was checked"]
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "log", "--diff-filter=MDR", "--name-status", "--format=@%H", "--", ":(glob)**/records/*.md"],
            capture_output=True, text=True, check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        return [f"--history: git could not list the history, so none was checked ({exc})"]
    acknowledged = acknowledged_overrides(root)
    failures: list[str] = []
    commit = ""
    for line in out.splitlines():
        if line.startswith("@"):
            commit = line[1:]
        elif line.strip() and commit and not any(commit.startswith(a) for a in acknowledged):
            status, *paths = line.split("\t")
            verb = {"M": "modified", "D": "deleted"}.get(status[:1], "renamed")
            failures.append(f"{paths[0]}: an accepted record was {verb} in commit {commit[:7]} (R-05); acknowledge it with an '- overrides: {commit[:7]}' line in a new record")
    return failures


RECORD_TIME_TOLERANCE_SECONDS = 300


def record_time_warnings(root: Path) -> list[str]:
    """Warn for each record named for a time later than the commit that first added it.

    A record cannot be written after it was committed, so such a name is an invented or wrong time,
    and ordering records by name misplaces it (EAOM LF-13). Accepted records are create-only, so this
    warns instead of failing: the record cannot be renamed, but a reader can order it by history.
    """
    if not (root / ".git").exists():
        return []
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "log", "--diff-filter=A", "--name-only", "--format=@%ct", "--", ":(glob)**/records/*.md"],
            capture_output=True, text=True, check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return []
    added: dict[str, int] = {}
    stamp = 0
    for line in out.splitlines():
        if line.startswith("@"):
            stamp = int(line[1:])
        elif line.strip():
            added[line.strip()] = stamp  # git log runs newest first, so the last write is the first add
    warnings: list[str] = []
    per_scope: dict[str, list[tuple[int, float, str]]] = {}
    for path, committed in sorted(added.items()):
        name = Path(path).name
        if not RECORD_NAME.match(name):
            continue
        try:
            named = datetime.strptime(name[:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            warnings.append(f"{path}: filename timestamp '{name[:16]}' is not a valid UTC calendar date (LF-13)")
            continue
        late = int(named - committed)
        if late > RECORD_TIME_TOLERANCE_SECONDS:
            when = datetime.fromtimestamp(committed, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            warnings.append(
                f"{path}: named {late // 60} min after the commit that first added it ({when}); "
                "its stated time cannot be trusted, so order it by history (LF-13)"
            )
        per_scope.setdefault(Path(path).parent.as_posix(), []).append((committed, named, path))
    for _, items in sorted(per_scope.items()):
        items.sort(key=lambda item: (item[0], item[2]))
        max_named = -1.0
        max_committed = 0
        max_path = ""
        for committed, named, path in items:
            if max_path and committed > max_committed + RECORD_TIME_TOLERANCE_SECONDS and named < max_named:
                warnings.append(
                    f"{path}: first committed later than {max_path} but named with an earlier timestamp; "
                    "filename order contradicts commit order, so verify chronology by history (LF-13)"
                )
            if named > max_named:
                max_named = named
                max_committed = committed
                max_path = path
    return warnings


LEARNING_SOURCE = re.compile(r"\b(\d{8}T\d{6}Z-[a-z0-9][a-z0-9-]*)\b")


def check_learning(scope: Path, root: Path) -> list[str]:
    learning = scope / "learning.md"
    if not learning.is_file():
        return []
    where = learning.relative_to(root).as_posix()
    head = "\n".join(learning.read_text(encoding="utf-8", errors="replace").splitlines()[:6])
    warnings: list[str] = []
    if not re.search(r"derived view", head, re.I):
        warnings.append(f"{where}: not labelled a derived view (R-19)")
    named = LEARNING_SOURCE.findall(head)
    records = scope / "records"
    if records.is_dir():
        existing = {r.stem for r in records.glob("*.md") if RECORD_NAME.match(r.name)}
        newest = max(existing, default="")
        if newest and not named:
            warnings.append(f"{where}: does not name a source record id; staleness cannot be verified (R-19)")
        elif named and existing:
            missing_named = [n for n in named if n not in existing]
            if missing_named:
                warnings.append(f"{where}: names nonexistent source record id(s): {', '.join(missing_named)} (R-19)")
            elif newest > max(named):
                warnings.append(f"{where}: derived from {max(named)}, but the scope has a newer record {newest}; the view is stale (R-19)")
    return warnings


def tracked_generated(root: Path) -> list[str]:
    try:
        out = subprocess.run(["git", "-C", str(root), "ls-files"], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return []
    return [f"{line}: a tracked file under generated/ (disposable reading aids are not committed)"
            for line in out.splitlines() if "/generated/" in "/" + line]


def symlinks(root: Path) -> list[Path]:
    found: list[Path] = []
    for folder, names, files in os.walk(root):
        names[:] = [n for n in names if n != ".git"]
        found += [Path(folder, n) for n in names + files if Path(folder, n).is_symlink() or getattr(os.path, "isjunction", lambda p: False)(Path(folder, n))]
    return sorted(found)


def check(root: Path) -> tuple[list[str], list[str]]:
    failures: list[str] = []
    warnings: list[str] = []
    if not (root / ".acm-root").is_file():
        failures.append("no .acm-root marker at the memory root")
    for hidden in sorted(root.rglob(".acm")):
        if ".git" not in hidden.relative_to(root).parts and hidden.is_dir():
            failures.append(f"{hidden.relative_to(root).as_posix()}: a hidden .acm/ folder inside the memory (a scope is a folder)")
    for link in symlinks(root):
        failures.append(f"{link.relative_to(root).as_posix()}: a symbolic link inside the memory (R-15: a link can leave the memory)")
    for scope in scopes(root):
        where = scope.relative_to(root).as_posix() or "."
        for name in RETIRED:
            if (scope / name).exists():
                failures.append(f"{where}/{name}: retired file name")
        goal = scope / "goal.md"
        if goal.is_file():
            failures += [f"{goal.relative_to(root).as_posix()}: {m}" for m in check_goal(goal)]
        record_failures, record_warnings = check_records(scope, root)
        failures += record_failures
        warnings += record_warnings
        warnings += check_learning(scope, root)
    failures += check_bindings(root)
    warnings += tracked_generated(root)
    return failures, warnings


def main(argv: list[str]) -> int:
    history = "--history" in argv
    argv = [a for a in argv if a != "--history"]
    if len(argv) != 2 or argv[1] in {"-h", "--help"}:
        print(__doc__)
        return 2
    root = Path(argv[1]).resolve()
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2
    failures, warnings = check(root)
    if history:
        failures += history_failures(root)
        warnings += record_time_warnings(root)
    for message in warnings:
        print(f"WARN  {message}")
    for message in failures:
        print(f"FAIL  {message}")
    count = len(scopes(root)) if root.is_dir() else 0
    print(f"{'FAIL' if failures else 'PASS'}: {count} scope(s) checked, {len(failures)} failure(s), {len(warnings)} warning(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
