#!/usr/bin/env python3
"""record.py — write and read records for the resolved memory scope.

Replaces the kiroku-*.ps1 family from v2. Pure-Python, zero dependencies.

The scope is resolved as record/SKILL.md "Where memory lives" defines: the work
repository (cwd or $RECORD_ROOT) is bound by its git root commits to exactly one
`repositories/<id>/repository.json` in the memory repositories listed in
~/.acm/memories ($ACM_MEMORIES_FILE overrides the registry path). Work outside any git repository uses
the memory-wide scope of the one registered memory, or of the one named with --memory. A bound scope
uses create-only records in `records/`. An unbound repository that already has an
in-repo `.acm/` is legacy memory and keeps its single `audit-trail.md`.

Subcommands:
  resolve
      Print the bound scope path, or the unbound/ambiguous/unavailable reason
      on stderr with exit code 2/3/4.

  new --slug=<slug> [--target=<target>] [--skill=<skill>] [--body-file=<path>]
      Bound scope: create the record records/<UTC yyyyMMddTHHmmssZ>-<slug>.md
      (create-only; an identical resubmission is a no-op, a different record
      with the same identifier is an error). With --body-file the tool adds the
      header lines it knows (record, format, time, scope, repository, mandate,
      and actor-mode: human-guided unless the body states it) that the body lacks, and refuses a body whose `- record:` line names another
      identifier. Legacy scope: append a stub to audit-trail.md and
      print its line range.

  summary
      Print the most recent entry. Suitable for a 60-second observer view.

  index [--target=<target>]
      Print a per-iteration timeline: date, slug, outcome, and decisions.
      Shows convergence direction at a glance. Optionally filter by target.
      Print only; nothing is written.

  markers [--write]
      Print (or write to generated/trail-markers.md and, once the recent
      window is full, generated/trail-markers-archive.md) a compact
      chronological extract of every [!REALIZATION] and [!REVERSAL] marker
      from the trail. Generated, disposable, never required reading.

index, markers and summary read a legacy audit-trail.md first, then the
records/ records in filename order.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple


def _resolve_root() -> Path:
    """Resolve the target repo root.

    Order: $RECORD_ROOT env var, else current working directory.
    record.py lives in the skills install (read-only); it always writes
    into the target repo, never into its own folder.
    """
    env = os.environ.get("RECORD_ROOT")
    if env:
        return Path(env).resolve()
    return Path.cwd().resolve()


ROOT = _resolve_root()


def _resolve_log(scope: str | None) -> Path:
    """Locate audit-trail.md for the repo scope or a named task scope (.acm/<scope>/)."""
    acm_dir = ROOT / ".acm"
    if scope:
        acm_dir = acm_dir / scope
    return acm_dir / "audit-trail.md"


LOG = _resolve_log(os.environ.get("ACM_SCOPE"))


class Resolution(NamedTuple):
    status: str  # bound | unbound | ambiguous | unavailable
    reason: str
    scope: Path | None = None
    memory: Path | None = None
    repo_id: str = ""
    root_commit: str = ""


EXIT_CODES = {"bound": 0, "unbound": 2, "ambiguous": 3, "unavailable": 4}


def _registry_path() -> Path:
    env = os.environ.get("ACM_MEMORIES_FILE")
    return Path(env).expanduser() if env else Path.home() / ".acm" / "memories"


def _git(cwd: Path, *arguments: str) -> str | None:
    try:
        result = subprocess.run(["git", "-C", str(cwd), *arguments], capture_output=True, text=True)
    except OSError:
        return None
    return result.stdout if result.returncode == 0 else None


def _memory_revision(memory: Path) -> str:
    """HEAD of the memory repository itself, never of a repository enclosing it."""
    top = (_git(memory, "rev-parse", "--show-toplevel") or "").strip()
    if not top or Path(top).resolve() != memory.resolve():
        return ""
    return (_git(memory, "rev-parse", "HEAD") or "").strip()


def _root_commits(root: Path) -> set[str]:
    out = _git(root, "rev-list", "--max-parents=0", "HEAD") or ""
    return {line.strip().lower() for line in out.splitlines() if line.strip()}


def _remote_urls(root: Path) -> set[str]:
    out = _git(root, "config", "--get-regexp", r"^remote\..*\.url$") or ""
    return {_normal_url(line.split(None, 1)[1]) for line in out.splitlines() if " " in line}


def _normal_url(url: str) -> str:
    return url.strip().lower().rstrip("/").removesuffix(".git")


def resolve_binding(root: Path) -> Resolution:
    """Bind the work repository to one memory scope by root commit, never by name."""
    if (root / ".acm-root").is_file():
        memories = _registered_memories()
        if isinstance(memories, Resolution):
            if memories.status == "unavailable":
                return memories
        else:
            memory = root.resolve()
            if any(m.resolve() == memory for m in memories):
                return Resolution(
                    "bound",
                    f"memory repository itself at {memory}",
                    memory,
                    memory,
                    "none (memory-wide)",
                    "",
                )
    commits = _root_commits(root)
    if not commits:
        return Resolution("unbound", f"{root} has no git root commit, so it has no repository identity")
    if (_git(root, "rev-parse", "--is-shallow-repository") or "").strip() == "true":
        return Resolution("unavailable", f"{root} is a shallow clone, so its root commit is not the repository's identity; fetch the full history first (git fetch --unshallow)")
    registry = _registry_path()
    if not registry.exists():
        return Resolution("unbound", f"no memory registry at {registry}")
    try:
        entries = registry.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        return Resolution("unavailable", f"memory registry {registry} is unreadable: {exc}")

    seen: set[Path] = set()
    matches: list[Resolution] = []
    for raw in entries:
        entry = raw.strip()
        if not entry or entry.startswith("#"):
            continue
        memory = Path(entry).expanduser()
        if not memory.is_absolute():
            return Resolution("unavailable", f"registry entry is not an absolute path: {entry}")
        if not (memory / ".acm-root").is_file():
            return Resolution("unavailable", f"registered memory repository {memory} is missing or has no .acm-root")
        real = memory.resolve()
        if real in seen:
            continue
        seen.add(real)
        for binding in sorted((memory / "repositories").glob("*/repository.json")):
            try:
                data = json.loads(binding.read_text(encoding="utf-8-sig"))
                bound = data["root_commits"]
                if not isinstance(bound, list):
                    raise TypeError("root_commits is not a list")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                return Resolution("unavailable", f"binding {binding} is unreadable: {exc}")
            shared = sorted(commits.intersection(str(c).strip().lower() for c in bound))
            if not shared:
                continue
            locators = {_normal_url(str(u)) for u in data.get("locators") or []}
            if locators and not locators & _remote_urls(root):
                return Resolution(
                    "ambiguous",
                    f"{root} shares root commit {shared[0][:12]} with {binding}, but none of its remotes matches the binding's locators; "
                    "it may be a fork or a copy (R-13). Add this clone's URL to the locators with the operator's confirmation, or leave it unbound",
                )
            scope = binding.parent
            if not scope.resolve().is_relative_to(real):
                return Resolution("unavailable", f"scope {scope} resolves outside its memory repository {memory}")
            repo_id = str(data.get("id") or binding.parent.name)
            matches.append(Resolution("bound", f"bound by {binding}", scope, memory, repo_id, shared[0]))

    if not matches:
        listed = ", ".join(sorted(commits))
        return Resolution("unbound", f"no repository.json in the memory repositories listed in {registry} has root commit {listed}")
    if len(matches) > 1:
        sources = "; ".join(m.reason.removeprefix("bound by ") for m in matches)
        return Resolution("ambiguous", f"{len(matches)} bindings match this repository: {sources}")
    return matches[0]


def _registered_memories() -> list[Path] | Resolution:
    registry = _registry_path()
    if not registry.exists():
        return Resolution("unbound", f"no memory registry at {registry}")
    try:
        entries = registry.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        return Resolution("unavailable", f"memory registry {registry} is unreadable: {exc}")
    found: list[Path] = []
    for raw in entries:
        entry = raw.strip()
        if not entry or entry.startswith("#"):
            continue
        memory = Path(entry).expanduser()
        if not memory.is_absolute() or not (memory / ".acm-root").is_file():
            return Resolution("unavailable", f"registered memory repository {entry} is not an absolute path with .acm-root")
        if memory.resolve() not in {m.resolve() for m in found}:
            found.append(memory)
    return found


def resolve_memory_wide(named: str | None) -> Resolution:
    """Work not tied to a repository uses the memory-wide scope of the one registered memory, or of the one named."""
    memories = _registered_memories()
    if isinstance(memories, Resolution):
        return memories
    if named:
        wanted = Path(named).expanduser().resolve()
        chosen = [m for m in memories if m.resolve() == wanted]
        if not chosen:
            return Resolution("unavailable", f"--memory {named} is not a memory listed in {_registry_path()}")
    elif len(memories) == 1:
        chosen = memories
    elif not memories:
        return Resolution("unbound", f"no memory repository is listed in {_registry_path()}")
    else:
        return Resolution("ambiguous", f"{len(memories)} memories are registered; name one with --memory for memory-wide work")
    memory = chosen[0]
    return Resolution("bound", f"memory-wide scope of {memory}", memory, memory, "none (memory-wide)", "")


class Target(NamedTuple):
    acm: Path  # the active scope directory
    records: bool  # True: create-only records/ records; False: legacy single file
    resolution: Resolution
    task: str | None


_RESERVED = {"records", "tasks", "evidence", "generated"}


def _escape_component(name: str) -> str:
    """A code folder named like a scope entry gets one extra leading underscore, so a path can never be read as a scope entry."""
    return "_" + name if name.lower() in _RESERVED or name.lower().endswith(".md") or name.startswith("_") else name


def _select_target(task: str | None, code_path: str | None = None, memory: str | None = None) -> tuple[Target | None, Resolution]:
    if task and (task in {".", ".."} or re.search(r"[\\/:]", task)):
        return None, Resolution("unavailable", f"invalid task scope name: {task!r}")
    parts = [p for p in re.split(r"[\\/]", code_path or "") if p]
    if code_path and (not parts or any(p in {".", ".."} or ":" in p for p in parts)):
        return None, Resolution("unavailable", f"invalid path scope: {code_path!r}")
    res = resolve_binding(ROOT)
    if res.status == "bound":
        assert res.scope is not None and res.memory is not None
        if parts and res.repo_id == "none (memory-wide)":
            return None, Resolution("unavailable", "path scopes belong to a repository; memory-wide work has none")
        acm = res.scope.joinpath("paths", *[_escape_component(p) for p in parts]) if parts else res.scope
        if task == "skills" and res.repo_id == "none (memory-wide)" and res.scope.resolve() == res.memory.resolve():
            acm = res.memory / "skills"
        else:
            acm = acm / "tasks" / task if task else acm
        if not acm.resolve().is_relative_to(res.memory.resolve()):
            return None, Resolution("unavailable", f"scope {acm} resolves outside its memory repository {res.memory}")
        return Target(acm, True, res, task), res
    if res.status == "unbound" and parts and (ROOT / ".acm").is_dir():
        return None, Resolution("unavailable", "path scopes need a shared ACM; legacy in-repo memory has none")
    if res.status == "unbound" and (ROOT / ".acm").is_dir():
        acm = ROOT / ".acm" / task if task else ROOT / ".acm"
        return Target(acm, False, res, task), res
    if res.status == "unbound" and not _root_commits(ROOT):
        if parts:
            return None, Resolution("unavailable", "path scopes belong to a repository; memory-wide work has none")
        wide = resolve_memory_wide(memory)
        if wide.status != "bound":
            return None, wide
        assert wide.scope is not None and wide.memory is not None
        if task == "skills":
            acm = wide.scope / "skills"
        else:
            acm = wide.scope / "tasks" / task if task else wide.scope
        if not acm.resolve().is_relative_to(wide.memory.resolve()):
            return None, Resolution("unavailable", f"scope {acm} resolves outside its memory repository {wide.memory}")
        return Target(acm, True, wide, task), wide
    return None, res


def _report_unresolved(res: Resolution) -> int:
    print(f"{res.status}: {res.reason}", file=sys.stderr)
    if res.status == "unbound":
        print(
            "no memory read or written and no .acm/ created in the work repository; "
            "to bind it, add repositories/<id>/repository.json with its root commit to a registered "
            "memory repository, with the operator's confirmation",
            file=sys.stderr,
        )
    return EXIT_CODES[res.status]


def _note_legacy(target: Target) -> None:
    if not target.records:
        print(
            f"legacy in-repo memory at {target.acm} ({target.resolution.reason}); "
            "recording in its existing single-file format; migration to a memory repository is recommended",
            file=sys.stderr,
        )


TARGET: Target | None = None

ENTRY_HEADING = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2})\s+[\u2014-]\s+(.+?)\s*$")
# Any level-2 heading is an entry boundary, canonical or not. Recognising only
# the canonical form meant a drifted heading matched nothing and its body was
# appended to the PREVIOUS entry -- silently reattributing that entry's markers
# and decisions to a different run. Boundaries must be structural; format
# compliance is checked separately (and loudly) by verify.py.
ANY_HEADING = re.compile(r"^##\s+(.+?)\s*$")
# Tolerant salvage for drifted headings: leading ISO date with any separator,
# or a bare "Entry: <slug>" label.
LOOSE_DATED_HEADING = re.compile(r"^(\d{4}-\d{2}-\d{2})\s*\W+\s*(.+?)\s*$")
ENTRY_LABEL_HEADING = re.compile(r"^Entry:\s*(.+?)\s*$")
# Date carried in the entry body when the heading itself lacks one.
BODY_DATE = re.compile(r"^-\s+(?:\*\*)?[Dd]ate(?:\*\*)?:\s*(\d{4}-\d{2}-\d{2})")
RECORD_NAME = re.compile(r"^\d{8}T\d{6}Z-[a-z0-9][a-z0-9-]*\.md$")
META_FIELD = re.compile(r"^-\s+(target|outcome|delta):\s*(.+)$")
STATE_FIELD = re.compile(
    r"^-\s+(submission-state|acceptance-receipt|projection-state|conflict-state|"
    r"retention-state|retention-policy-revision|sensitivity-or-data-class|training-use-policy):\s*(.*)$"
)
MARKER = re.compile(
    r"(?:^\s*(?:[-*]\s+|\d+\.\s+)?|[.!?][ \t]+)"
    r"(?:\*\*`?)?\[!(DECISION|REVERSAL|REALIZATION|CORRECTION)\](?:`?\*\*)?[ \t]+(.+?)\s*$"
)

# generated/trail-markers.md is read at the start of every run (improve/learn/intent step 1).
# Without a bound, it grows by every [!REALIZATION]/[!REVERSAL] marker forever,
# making that mandatory read progressively more expensive with no ceiling.
# Keep only the most recent N markers in the live file; older ones move to
# generated/trail-markers-archive.md, read only when the recent window doesn't cover what's
# needed. Mirrors the CHANGELOG.md / archive/v2 split already used in this repo.
MARKERS_RECENT_COUNT = 60

LEGACY_HEADER = """\

## {date} \u2014 {slug}

- target: {target}
- operator: TODO
- agent: TODO (model family and version, e.g. Claude Fable 5.1; mark operator-stated identity as such - the host product alone is not a family)
- actor-mode: human-guided
- skill: {skill}
- skills: {skills}
- tools: {tools}
- outcome: TODO
- delta: TODO
- sensitivity-or-data-class: unresolved
- retention-state: unresolved
- retention-policy-revision: unresolved
- training-use-policy: unresolved
- provenance: agent-self-report
- source-or-derivation: source
- conflict-state: unknown
- projection-state: unavailable
- submission-state: local-legacy
- acceptance-receipt: unknown/unavailable
- independent-evidence-state: none
- independent-evidence-receipt: none
"""

# A bound-scope record carries the attribution record/SKILL.md requires (ACM R-16); a record without a `format` line is format 1.
RECORD_HEADER = """\
## {date} \u2014 {slug}

- record: {record_id}
- format: 1
- time: {time}
- scope: {scope}
- repository: {repository}
- target: {target}
- operator: TODO
- agent: TODO (model family and version as the host exposes or the operator states; "unknown" if neither, never invented)
- actor-mode: human-guided
- authority: TODO (the prompt, goal or delegation this work acts under)
- session: TODO (the host's session or run identifier; "unknown" when not exposed)
- mandate: {mandate}
- skill: {skill}
- skills: {skills}
- tools: {tools}
- outcome: TODO
- delta: TODO
- sensitivity-or-data-class: TODO (policy class or unresolved; never inferred)
- retention-state: TODO (retained, withheld, held, erasure or unresolved)
- retention-policy-revision: TODO (policy revision or unresolved)
- training-use-policy: TODO (policy reference or unresolved)
- provenance: agent-self-report
- source-or-derivation: source
- conflict-state: unknown
- projection-state: unavailable
- submission-state: TODO (local-create, rejected, queued, quarantined, local-legacy or unknown/unavailable; accepted only by external receipt)
- acceptance-receipt: TODO (durable receipt reference or unknown/unavailable)
- independent-evidence-state: TODO (active, unavailable, none or receipt-backed)
- independent-evidence-receipt: TODO (durable capture receipt or none)
"""

STUB_BODY = """\

### Interpretation of the ask

TODO

### Examination

TODO

### Decision

[!DECISION] TODO

### Prediction

TODO — state a falsifiable prediction of what this change will achieve and what will not happen, before taking action.

### Action

TODO — detail what was done, and explicitly compare the actual outcome to the prediction above.

### Reflection

**Falsifiable claim about the target's current state:**

TODO — a specific, disprovable statement about what is true of the target right now.

**Named blind spot:**

TODO — what this examination likely missed, and why.

**Imagined-reader pushback:**

TODO — the strongest objection from someone who knows the target better.

**Across-trail trigger evaluation** *(every entry — one line per trigger, with brief evidence from the trail; bare "N/A" is not allowed)*:

- *Recurring finding-class:* TODO (FIRED / not fired — evidence from last N entries)
- *About to declare silence:* TODO
- *Contradicts prior [!REALIZATION]:* TODO
- *Operator explicitly asked:* TODO

**Across-trail macro-Hansei** *(only if a trigger above fired; otherwise omit this subsection)*:

TODO — replace this line with the macro-Hansei, or delete this subsection when no trigger fired; do not write a second one above it.

### Candidate Next Moves

*(One ranked list of candidate moves visible from this iteration. Operator may pick, redirect, or ignore. Omit if convergence was declared.)*

1. TODO
"""


def _read_text(path: Path) -> str:
    """Read a trail file, gracefully falling back if utf-8 strict decoding fails."""
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        # Fallback for Windows-1252 / ANSI encoded files containing em-dashes etc.
        return path.read_text(encoding="utf-8", errors="replace")


def _safe_read_log() -> str:
    return _read_text(LOG)


def record_file_text(name: str, text: str) -> str:
    """A one-record file may omit its heading: its name already holds the date and slug.

    Supply the canonical heading from the name so every reader parses such a file as one entry.
    """
    if not RECORD_NAME.match(name):
        return text
    first = next((line for line in text.splitlines() if line.strip()), "")
    if first.startswith("## "):
        return text
    stem = name[:-3]
    date = f"{stem[0:4]}-{stem[4:6]}-{stem[6:8]}"
    # Without its own heading the whole file is one entry, so its level-2 headings are sections.
    body = re.sub(r"(?m)^## ", "### ", text)
    return f"## {date} \u2014 {stem[17:]}\n\n" + body


def _record_files() -> list[Path]:
    records_dir = LOG.parent / "records"
    return sorted(records_dir.glob("*.md")) if TARGET is not None and TARGET.records and records_dir.is_dir() else []


def _sources_exist() -> bool:
    return LOG.exists() or bool(_record_files())


def _read_sources() -> str:
    """Legacy audit-trail.md first, then the records/ files in filename (UTC) order."""
    parts = [_safe_read_log()] if LOG.exists() else []
    parts.extend(record_file_text(p.name, _read_text(p)) for p in _record_files())
    return "\n".join(part if part.endswith("\n") else part + "\n" for part in parts)


def _parse_sources() -> list[dict]:
    """Parse legacy and bound records without allowing one file to merge into another."""
    entries: list[dict] = []
    if LOG.exists():
        entries.extend(_parse_entries(_safe_read_log()))
    for path in _record_files():
        parsed = _parse_entries(record_file_text(path.name, _read_text(path)))
        if RECORD_NAME.match(path.name) and len(parsed) != 1:
            raise RuntimeError(f"{path} must contain exactly one canonical record entry")
        entries.extend(parsed)
    return entries


def _source_label() -> str:
    if TARGET is None or not TARGET.records:
        return "`.acm/audit-trail.md`"
    count = len(_record_files())
    legacy = "the legacy `audit-trail.md` and " if LOG.exists() else ""
    memory = TARGET.resolution.memory
    revision = _memory_revision(memory) if memory else ""
    return (
        f"{legacy}{count} `records/` record(s) at memory revision {revision or 'unknown'} "
        "(derived view: generate locally on demand or in the Learn step; ordinary writers do not commit it)"
    )


def _missing_sources() -> int:
    print(f"ERROR: no trail in {LOG.parent} ({LOG.name} or records/ records).", file=sys.stderr)
    return 1


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "record"


def _create_record(trail: Path, stamp: str, slug: str, render) -> tuple[Path, bool]:
    """Create-only acceptance: identical resubmission is a no-op; a different record with the same identifier fails."""
    trail.mkdir(parents=True, exist_ok=True)
    record_id = f"{stamp}-{slug}"
    path = trail / f"{record_id}.md"
    content = render(record_id)
    try:
        with path.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        return path, True
    except FileExistsError:
        if _read_text(path) == content:
            return path, False
        raise RuntimeError(f"record {record_id} already exists with different content; nothing was written (run again for a new timestamp)")


def _mandate_hash(scope: Path, memory: Path) -> str:
    """sha256 of the narrowest governing goal.md (the scope's, else the next broader one), or 'none'."""
    folder = scope.resolve()
    top = memory.resolve()
    while True:
        goal = folder / "goal.md"
        if goal.is_file():
            return "sha256:" + hashlib.sha256(goal.read_bytes()).hexdigest()[:12]
        if folder == top or top not in folder.parents:
            return "none"
        folder = folder.parent


MACHINE_FIELDS = ("record", "format", "time", "scope", "repository", "mandate", "skills", "tools")
POLICY_FIELD_DEFAULTS = {
    "sensitivity-or-data-class": "unresolved",
    "retention-state": "unresolved",
    "retention-policy-revision": "unresolved",
    "training-use-policy": "unresolved",
    "provenance": "agent-self-report",
    "source-or-derivation": "source",
    "conflict-state": "unknown",
    "projection-state": "unavailable",
    "submission-state": "local-create",
    "acceptance-receipt": "unknown/unavailable",
    "independent-evidence-state": "none",
    "independent-evidence-receipt": "none",
}


SKILLS_MANIFEST = "acs-install.json"


def _default_skills_dir() -> Path:
    if os.environ.get("ACS_SKILLS_DIR"):
        return Path(os.environ["ACS_SKILLS_DIR"])
    project_skills = ROOT / ".github" / "skills"
    if (project_skills / SKILLS_MANIFEST).is_file() or any(
        (project_skills / s).is_file() for s in ACS_CORE_SKILLS + ACS_OPTIONAL_SKILLS
    ):
        return project_skills
    return Path.home() / ".copilot" / "skills"


def _skills_clone() -> Path | None:
    """The skills clone this helper runs from, when it holds the skills."""
    clone = Path(__file__).resolve().parents[2]
    return clone if (clone / "improve" / "SKILL.md").is_file() else None


def _sha256(path: Path) -> str | None:
    try:
        return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


ACS_CORE_SKILLS = (
    "intent/SKILL.md",
    "goal/SKILL.md",
    "improve/SKILL.md",
    "record/SKILL.md",
    "learn/SKILL.md",
)
ACS_OPTIONAL_SKILLS = ("converge/SKILL.md", "probe/SKILL.md")


def skills_status(directory: Path | None = None, clone: Path | None = None) -> tuple[str, list[str]]:
    """Compare installed skill files with the installer's manifest and, when given, with a source clone.

    Returns a one-line status for a record's `skills` field and the changed files. A missing or
    unreadable manifest is `unknown`; a file whose hash differs, or that is missing, is changed.
    Known optional ACS skills present on disk but omitted from the manifest are reported as
    `unlisted` so they cannot escape provenance checks after a default reinstall. A source file
    that differs from its installed copy makes the install `outdated`: reinstall (EAOM LF-12).
    """
    folder = directory or _default_skills_dir()
    manifest = folder / SKILLS_MANIFEST
    try:
        data = json.loads(manifest.read_text(encoding="utf-8-sig"))
        files = dict(data["files"])
    except (OSError, ValueError, KeyError, TypeError):
        return f"unknown (no readable {SKILLS_MANIFEST} in {folder})", []
    source = str(data.get("source") or "").strip()
    if not source or source.lower() == "unknown":
        label = "unknown"
        changed: list[str] = ["source (unknown)"]
    else:
        label = source[:12] + (" +uncommitted" if data.get("source_dirty") is True else "")
        changed = []
    unlisted: list[str] = []
    outdated: list[str] = []
    for name, expected in sorted(files.items()):
        actual = _sha256(folder / name)
        if actual is None:
            changed.append(f"{name} (missing)")
            continue
        if actual != str(expected).lower():
            changed.append(name)
        if clone is not None and (clone / name).is_file() and _sha256(clone / name) != actual:
            outdated.append(name)
    for core in ACS_CORE_SKILLS:
        if core not in files:
            changed.append(f"{core} (missing from manifest)")
    for opt in ACS_OPTIONAL_SKILLS:
        if opt not in files and (folder / opt).is_file():
            unlisted.append(opt)
    parts: list[str] = []
    if changed:
        parts.append(f"changed: {', '.join(changed)}")
    if unlisted:
        parts.append(f"unlisted: {', '.join(unlisted)}")
    status = f"{label} {'; '.join(parts)}" if parts else f"{label} unchanged"
    if outdated:
        status += f"; outdated against {clone}: {', '.join(outdated)} (reinstall)"
    return status, changed + unlisted + outdated


def cmd_skills(args: argparse.Namespace) -> int:
    source = None if args.source == "none" else Path(args.source) if args.source else _skills_clone()
    status, _ = skills_status(Path(args.dir) if args.dir else None, source)
    print(f"skills: {status}")
    return 0 if status.endswith(" unchanged") else 1


TOOLS_MANIFEST = "acs-tools.json"


def _canonical_tool_sha256(defn: object) -> str:
    payload = json.dumps(defn, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def tools_status(
    manifest_path: Path | None = None,
    definitions_path: Path | None = None,
) -> tuple[str, list[str]]:
    """Compare available tool definitions against an operator-approved acs-tools.json manifest (EAOM LF-15).

    Manifest format: {"tools": {"<name>": "sha256:<hex>", ...}}.
    Definitions format: [{"name": "...", ...}, ...] or {"<name>": {...}, ...}.
    When either manifest or host tool definitions are unavailable, reports unknown — host dependency; not met.
    """
    operator_dir = Path(os.environ.get("ACS_SKILLS_DIR") or Path.home() / ".copilot" / "skills")
    mpath = manifest_path or (operator_dir / TOOLS_MANIFEST)
    try:
        mdata = json.loads(mpath.read_text(encoding="utf-8-sig"))
        approved = {str(k): str(v).lower() for k, v in dict(mdata["tools"]).items()}
    except (OSError, ValueError, KeyError, TypeError):
        return f"unknown - host dependency; not met (no readable {TOOLS_MANIFEST})", []

    if definitions_path is None:
        return "unknown - host dependency; not met (host tool definitions unavailable)", []

    try:
        raw_defs = json.loads(definitions_path.read_text(encoding="utf-8-sig"))
        if isinstance(raw_defs, list):
            current = {}
            duplicates: list[str] = []
            for item in raw_defs:
                if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].strip():
                    raise TypeError("tool definition list items must be objects with a non-empty string 'name'")
                name = item["name"]
                if name in current:
                    duplicates.append(name)
                current[name] = item
            if duplicates:
                dups = sorted(set(duplicates))
                return (
                    f"unknown - host dependency; not met (duplicate tool definitions: {', '.join(dups)})",
                    dups,
                )
        elif isinstance(raw_defs, dict):
            current = {str(k): v for k, v in raw_defs.items()}
        else:
            raise TypeError("unsupported tool definitions shape")
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown - host dependency; not met (unreadable tool definitions)", []

    manifest_hash = hashlib.sha256(
        json.dumps(approved, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:12]
    defs_hash = hashlib.sha256(
        json.dumps(current, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:12]
    changed: list[str] = []
    unapproved: list[str] = []
    for name, defn in sorted(current.items()):
        if name not in approved:
            unapproved.append(name)
            continue
        if _canonical_tool_sha256(defn) != approved[name]:
            changed.append(name)

    parts: list[str] = []
    if changed:
        parts.append(f"changed: {', '.join(changed)}")
    if unapproved:
        parts.append(f"unapproved: {', '.join(unapproved)}")
    if not parts:
        return f"defs:{defs_hash} manifest:{manifest_hash} unchanged", []
    return f"defs:{defs_hash} manifest:{manifest_hash} {'; '.join(parts)}", changed + unapproved


def cmd_tools(args: argparse.Namespace) -> int:
    mpath = Path(args.manifest) if args.manifest else None
    dpath = Path(args.definitions) if args.definitions else None
    status, _ = tools_status(mpath, dpath)
    print(f"tools: {status}")
    return 0 if status.endswith(" unchanged") else 1


def _with_machine_fields(body: str, values: dict[str, str]) -> str:
    """Add the header lines the tool knows that a finished body lacks; refuse a body that names another identifier."""
    lines = body.replace("\r\n", "\n").split("\n")
    if not lines or not ENTRY_HEADING.match(lines[0]):
        raise RuntimeError("record body must begin with a canonical '## YYYY-MM-DD — slug' entry heading")
    in_fence = False
    for line in lines[1:]:
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence and ANY_HEADING.match(line):
            raise RuntimeError("record body must contain exactly one entry; found another '##' heading")
    start = 1
    end = start
    while end < len(lines) and not lines[end].startswith("###"):
        end += 1
    present: dict[str, str] = {}
    for line in lines[start:end]:
        match = re.match(r"^-\s+([a-z-]+):\s*(.*)$", line)
        if not match:
            continue
        name, value = match.group(1), match.group(2).strip()
        if name in present:
            raise RuntimeError(f"record header repeats '- {name}:'; conflicting metadata is rejected")
        if name in set(MACHINE_FIELDS) | set(POLICY_FIELD_DEFAULTS) and not value:
            raise RuntimeError(f"record header '- {name}:' cannot be empty")
        present[name] = value
    submission = present.get("submission-state")
    if submission == "accepted":
        raise RuntimeError(
            "record.py cannot self-declare submission-state: accepted; an external "
            "acceptance mechanism must create or reference the durable receipt"
        )
    evidence_state = present.get("independent-evidence-state", "").strip()
    evidence_receipt = present.get("independent-evidence-receipt", "").strip()
    if evidence_state in {"active", "receipt-backed"} and (
        not evidence_receipt
        or evidence_receipt in {"none", "TODO", "unknown", "unknown/unavailable"}
        or evidence_receipt.startswith("TODO ")
    ):
        raise RuntimeError(
            "record header declares active independent evidence without a durable independent-evidence-receipt"
        )
    if present.get("actor-mode", "human-guided") not in {"human-guided", "autonomous"}:
        raise RuntimeError("record header '- actor-mode:' must be human-guided or autonomous")
    if "record" in present and present["record"] != values["record"]:
        raise RuntimeError(f"the body's '- record: {present['record']}' names another identifier than {values['record']}; omit the line and the tool adds it")
    for name in MACHINE_FIELDS:
        if name != "record" and name in present and present[name] != values[name]:
            raise RuntimeError(
                f"the body's '- {name}: {present[name]}' differs from the machine-computed value "
                f"'{values[name]}'; omit the line and the tool adds it"
            )
    added = [f"- {name}: {values[name]}" for name in MACHINE_FIELDS if name not in present]
    if "actor-mode" not in present:
        added.append("- actor-mode: human-guided")  # ACS is the human-guided product; a body may say otherwise
    added.extend(
        f"- {name}: {default}"
        for name, default in POLICY_FIELD_DEFAULTS.items()
        if name not in present
    )
    if not added:
        return "\n".join(lines)
    if not any(lines[start:end]):
        added.append("")
    return "\n".join(lines[:start] + added + lines[start:])


def _new_record(args: argparse.Namespace) -> int:
    assert TARGET is not None
    res = TARGET.resolution
    assert res.memory is not None
    slug = _slugify(args.slug)
    body = None
    if args.body_file:
        if args.body_file == "-":
            raw = sys.stdin.buffer.read()
            try:
                body = raw.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                print(f"ERROR: --body-file - must be UTF-8 ({exc})", file=sys.stderr)
                return 1
        else:
            body = _read_text(Path(args.body_file))
    now = _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)
    mandate = _mandate_hash(TARGET.acm, res.memory)
    scope = TARGET.acm.relative_to(res.memory).as_posix()
    if not (TARGET.acm / "records").resolve().is_relative_to(res.memory.resolve()):
        print(f"ERROR: {TARGET.acm / 'records'} resolves outside its memory repository {res.memory}; nothing was written", file=sys.stderr)
        return 1

    repository = f"{res.repo_id} @ {res.root_commit}" if res.root_commit else res.repo_id

    tools_manifest = Path(args.tools_manifest) if getattr(args, "tools_manifest", None) else None
    tool_definitions = Path(args.tool_definitions) if getattr(args, "tool_definitions", None) else None
    tools_val = tools_status(tools_manifest, tool_definitions)[0]

    def render(record_id: str) -> str:
        if body is not None:
            return _with_machine_fields(body, {
                "record": record_id, "format": "1", "time": now.isoformat().replace("+00:00", "Z"), "scope": scope,
                "repository": repository, "mandate": mandate,
                "skills": skills_status(None, _skills_clone())[0],
                "tools": tools_val,
            })
        return RECORD_HEADER.format(
            date=now.date().isoformat(), slug=slug, record_id=record_id,
            time=now.isoformat().replace("+00:00", "Z"), scope=scope,
            repository=repository, target=args.target or "TODO",
            mandate=mandate, skill=args.skill or "improve", skills=skills_status(None, _skills_clone())[0],
            tools=tools_val,
        ) + STUB_BODY

    try:
        path, created = _create_record(TARGET.acm / "records", now.strftime("%Y%m%dT%H%M%SZ"), slug, render)
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    verb = "created record" if created else "identical local record replay"
    print(f"{verb}: {path}")
    if created:
        print("submission-state: local-create; no shared acceptance receipt supplied")
    else:
        print("submission-state: local idempotent replay; no new acceptance proved")
    return 0


def cmd_new(args: argparse.Namespace) -> int:
    if TARGET is not None and TARGET.records:
        return _new_record(args)
    if not LOG.exists():
        print(f"ERROR: {LOG} does not exist. Create it first (it should already be in the repo).", file=sys.stderr)
        return 1
    date = _dt.date.today().isoformat()
    tools_manifest = Path(args.tools_manifest) if getattr(args, "tools_manifest", None) else None
    tool_definitions = Path(args.tool_definitions) if getattr(args, "tool_definitions", None) else None
    stub = LEGACY_HEADER.format(
        date=date,
        slug=args.slug,
        target=args.target or "TODO",
        skill=args.skill or "improve",
        skills=skills_status(None, _skills_clone())[0],
        tools=tools_status(tools_manifest, tool_definitions)[0],
    ) + STUB_BODY
    if args.body_file:
        print("ERROR: --body-file applies to create-only records; legacy entries are appended as stubs.", file=sys.stderr)
        return 1
    existing = _safe_read_log()
    if not existing.endswith("\n"):
        existing += "\n"
    new_text = existing + stub
    LOG.write_text(new_text, encoding="utf-8")

    # Compute and print the line range of the new entry.
    start_line = existing.count("\n") + 1
    end_line = new_text.count("\n")
    print(f"appended stub: {LOG.relative_to(ROOT).as_posix()} lines {start_line}-{end_line}")
    print("submission-state: local-legacy; not accepted shared ACM source")
    print(f"  date: {date}")
    print(f"  slug: {args.slug}")
    return 0


def _new_entry(date: str, slug: str, dated: bool, heading_line: str = "") -> dict:
    return {
        "date": date,
        "slug": slug,
        "target": "",
        "outcome": "",
        "delta": "",
        "decisions": [],
        "reversals": [],
        "realizations": [],
        "corrections": [],
        "dated": dated,
        "states": {},
        "state_values": {},
        "duplicate_states": [],
        "lines": [heading_line] if heading_line else [],
    }


def _heading_to_entry(heading_text: str, prev_date: str, heading_line: str = "") -> dict:
    """Derive an entry from any level-2 heading, canonical or drifted.

    A drifted heading still opens a new entry so its content is never
    reattributed to the preceding run. When the heading carries no date, the
    previous entry's date is used provisionally and corrected if the body
    supplies an explicit one.
    """
    loose = LOOSE_DATED_HEADING.match(heading_text)
    if loose:
        return _new_entry(loose.group(1), loose.group(2), True, heading_line)
    label = ENTRY_LABEL_HEADING.match(heading_text)
    slug = label.group(1) if label else heading_text
    return _new_entry(prev_date, slug, False, heading_line)


def _parse_entries(text: str) -> list[dict]:
    """Parse .acm/audit-trail.md into a list of entry dicts."""
    lines = text.splitlines()
    entries: list[dict] = []
    current: dict | None = None
    last_date = ""
    pending_marker: tuple[str, int] | None = None
    in_fence = False
    in_header = False

    for line in lines:
        if line.strip().startswith("```"):
            in_fence = not in_fence
            pending_marker = None
            if current is not None:
                current["lines"].append(line)
            continue
        if in_fence:
            if current is not None:
                current["lines"].append(line)
            continue
        heading = ANY_HEADING.match(line)
        if heading:
            pending_marker = None
            if current is not None:
                entries.append(current)
            m = ENTRY_HEADING.match(line)
            if m:
                current = _new_entry(m.group(1), m.group(2), True, line)
            else:
                current = _heading_to_entry(heading.group(1), last_date, line)
            last_date = current["date"] or last_date
            in_header = True
            continue

        if current is None:
            continue

        current["lines"].append(line)

        if not current["dated"]:
            body_date = BODY_DATE.match(line)
            if body_date:
                current["date"] = body_date.group(1)
                current["dated"] = True
                last_date = body_date.group(1)

        if line.startswith("###"):
            in_header = False
            pending_marker = None
            continue

        if in_header:
            meta = META_FIELD.match(line)
            if meta:
                current[meta.group(1)] = meta.group(2).strip()
                continue
            state = STATE_FIELD.match(line)
            if state:
                key, val = state.group(1), state.group(2).strip()
                current["state_values"].setdefault(key, []).append(val)
                if key in current["states"]:
                    if key not in current["duplicate_states"]:
                        current["duplicate_states"].append(key)
                else:
                    current["states"][key] = val
                continue

        marker = MARKER.search(line)
        if marker and line[: marker.start()].count('"') % 2 == 0:
            kind = marker.group(1).lower() + "s"
            content = marker.group(2).strip()
            current[kind].append(content)
            pending_marker = (kind, len(current[kind]) - 1)
            continue

        if pending_marker and line.strip() and not line.startswith(("-", "*", "#", ">")):
            kind, index = pending_marker
            current[kind][index] = current[kind][index] + " " + line.strip()
        elif not line.strip():
            pending_marker = None

    if current is not None:
        entries.append(current)
    return entries


def parse_entries(text: str) -> list[dict]:
    """The one trail entry model shared by verify.py and audit_iterations.py."""
    return _parse_entries(text)


def entry_body(entry: dict) -> str:
    """The entry's text below its heading line."""
    return "\n".join(entry["lines"][1:] if entry["lines"] else [])


# A line still holding stub template text: a bare `TODO`, or `TODO` followed by
# the template's "(", "—", "-" or "or", after any list, label or marker prefix.
# Prose that merely mentions TODO is not a placeholder.
UNFILLED_PLACEHOLDER_LINE = re.compile(
    r"^\s*(?:(?:[-*]|\d+\.)\s+)?(?:\*[^*]+\*\s*|[A-Za-z][\w-]*:\s+)?(?:\[!DECISION\]\s*)?"
    r"TODO(?:\s*$|\s+(?:\(|\u2014|-|or\b))"
)


def unfilled_placeholder(entry: dict) -> str | None:
    """The first stub placeholder line left in the entry, if any."""
    for line in entry["lines"][1:]:
        if UNFILLED_PLACEHOLDER_LINE.match(line):
            return line
    return None


_EXCLUDED_SUBMISSIONS = {"rejected", "quarantined"}
_EXCLUDED_RETENTIONS = {
    "withheld",
    "held",
    "legal-hold",
    "erasure",
    "erasure-incomplete",
    "erased",
}


def _entry_degradation(entry: dict) -> list[str]:
    states = entry.get("states", {})
    reasons: list[str] = []
    for dup in entry.get("duplicate_states", ()):
        reasons.append(f"duplicate-{dup}")
    submission = states.get("submission-state", "local-legacy").strip()
    receipt = states.get("acceptance-receipt", "unknown/unavailable").strip()
    projection = states.get("projection-state", "unknown").strip()
    conflict = states.get("conflict-state", "unknown").strip()
    retention = states.get("retention-state", "").strip()
    if not submission:
        reasons.append("submission=missing")
    elif submission not in {"accepted", "rejected", "quarantined"}:
        reasons.append(f"submission={submission}")
    if submission == "accepted" and (
        not receipt
        or receipt in {"TODO", "unknown", "unknown/unavailable", "none"}
        or receipt.startswith("TODO ")
        or "submission-state" in entry.get("duplicate_states", ())
        or "acceptance-receipt" in entry.get("duplicate_states", ())
    ):
        reasons.append("accepted-without-receipt")
    elif submission in _EXCLUDED_SUBMISSIONS:
        reasons.append(f"submission={submission}")
    if not projection:
        reasons.append("projection=missing")
    elif projection != "current":
        reasons.append(f"projection={projection}")
    if not conflict:
        reasons.append("conflict=missing")
    elif conflict not in {"none", "resolved"}:
        reasons.append(f"conflict={conflict}")
    if not retention:
        reasons.append("retention=missing")
    elif retention != "retained":
        reasons.append(f"retention={retention}")
    for key in (
        "sensitivity-or-data-class",
        "retention-policy-revision",
        "training-use-policy",
    ):
        value = states.get(key, "").strip()
        if not value or value in {"TODO", "unresolved", "unknown", "unknown/unavailable"} or value.startswith("TODO "):
            reasons.append(f"{key}={value or 'missing'}")
    return list(dict.fromkeys(reasons))


def _entry_is_excluded(entry: dict) -> bool:
    state_values = entry.get("state_values")
    if state_values:
        submissions = {v.strip() for v in state_values.get("submission-state", ())}
        retentions = {v.strip() for v in state_values.get("retention-state", ())}
        return bool(submissions & _EXCLUDED_SUBMISSIONS or retentions & _EXCLUDED_RETENTIONS)
    states = entry.get("states", {})
    submission = states.get("submission-state", "").strip()
    retention = states.get("retention-state", "").strip()
    return submission in _EXCLUDED_SUBMISSIONS or retention in _EXCLUDED_RETENTIONS


def _render_index(entries: list[dict]) -> str:
    """Render entries as a terminal timeline."""
    lines: list[str] = []
    visible = [entry for entry in entries if not _entry_is_excluded(entry)]

    for i, e in enumerate(visible, 1):
        icon = "·" if "silence" in e["outcome"].lower() else "▸"
        lines.append(f"{icon} Run {i:>2}  {e['date']}  {e['slug']}")
        if e["outcome"]:
            lines.append(f"         outcome:  {e['outcome']}")
        if e["delta"] and e["delta"].upper() != "TODO":
            lines.append(f"         delta:    {e['delta']}")
        degradation = _entry_degradation(e)
        if degradation:
            lines.append(f"         state:    DEGRADED: {', '.join(degradation)}")
        for d in e["decisions"]:
            truncated = d if len(d) <= 80 else d[:77] + "..."
            lines.append(f"         decided:  {truncated}")
        for r in e["reversals"]:
            truncated = r if len(r) <= 80 else r[:77] + "..."
            lines.append(f"         REVERSAL: {truncated}")
        lines.append("")
    silence_count = sum(1 for e in visible if "silence" in e["outcome"].lower())
    change_count = len(visible) - silence_count
    lines.append(f"  {len(visible)} runs total — {change_count} with changes, {silence_count} silence")
    return "\n".join(lines)


def cmd_index(args: argparse.Namespace) -> int:
    if not _sources_exist():
        return _missing_sources()

    entries = [e for e in _parse_sources() if not _entry_is_excluded(e)]

    if not entries:
        print("(no usable records; all entries are rejected, quarantined or unavailable)")
        return 0

    target_filter: str | None = getattr(args, "target", None)
    if target_filter:
        entries = [e for e in entries if target_filter.lower() in e["target"].lower()]
        if not entries:
            print(f"(no entries matching target '{target_filter}')")
            return 0

    print(_render_index(entries))
    return 0


def _render_markers_page(items: list[tuple[str, str, str, str]], *, archived_count: int, is_archive: bool) -> str:
    """Render one markdown page (recent window or archive) of trail markers."""
    lines: list[str] = []
    banner = f"GENERATED from {_source_label()} by `record.py markers --write`. Do not edit. Safe to delete. Not required reading."
    if is_archive:
        lines.append("# Trail markers (archive)")
        lines.append("")
        lines.append(banner)
        lines.append("")
        lines.append("Markers older than the recent window kept in `trail-markers.md`. Read this only when the recent window doesn't cover what you're looking for — most runs will never need it.")
    else:
        lines.append("# Trail markers")
        lines.append("")
        lines.append(banner)
        lines.append("")
        lines.append("Compact chronological extract of the most recent `[!REALIZATION]` and `[!REVERSAL]` markers: what the loop has concluded across runs. Read this before reading the trail in full; reach for the trail only when an item here needs its surrounding context.")
        if archived_count:
            lines.append("")
            lines.append(f"Showing the most recent {len(items)} markers. {archived_count} older marker(s) are in `trail-markers-archive.md` — check there if the recent window doesn't cover what you're looking for.")
    lines.append("")
    if not items:
        lines.append("_(no markers found)_")
        return "\n".join(lines) + "\n"
    for date, slug, kind, content in items:
        lines.append(f"## {date} — {slug}")
        lines.append("")
        lines.append(f"**[!{kind}]** {content}")
        lines.append("")
    lines.append("---")
    lines.append("")
    realisation_count = sum(1 for it in items if it[2] == "REALIZATION")
    correction_count = sum(1 for it in items if it[2] == "CORRECTION")
    reversal_count = sum(1 for it in items if it[2] == "REVERSAL")
    lines.append(
        f"**{len(items)} markers — {realisation_count} realisations, "
        f"{reversal_count} reversals, {correction_count} corrections**"
    )
    return "\n".join(lines) + "\n"


def _render_markers(entries: list[dict], markdown: bool) -> str:
    """Render realization, reversal and correction markers across all entries.

    The compact marker extract — what the loop has concluded across runs.
    Each item carries its date+slug context so the source entry is locatable
    in log.md.
    """
    items: list[tuple[str, str, str, str]] = []  # (date, slug, kind, content)
    for e in entries:
        degradation = _entry_degradation(e)
        if _entry_is_excluded(e):
            continue
        prefix = f"[DEGRADED: {', '.join(degradation)}] " if degradation else ""
        for r in e["realizations"]:
            items.append((e["date"], e["slug"], "REALIZATION", prefix + r))
        for r in e["reversals"]:
            items.append((e["date"], e["slug"], "REVERSAL", prefix + r))
        for r in e["corrections"]:
            items.append((e["date"], e["slug"], "CORRECTION", prefix + r))

    if markdown:
        recent = items[-MARKERS_RECENT_COUNT:] if len(items) > MARKERS_RECENT_COUNT else items
        archived_count = len(items) - len(recent)
        return _render_markers_page(recent, archived_count=archived_count, is_archive=False)

    # Terminal format — full dump, not windowed (ad-hoc viewing, not the committed artifact).
    lines = []
    if not items:
        lines.append("(no realization, reversal or correction markers found)")
        return "\n".join(lines)
    for date, slug, kind, content in items:
        truncated = content if len(content) <= 100 else content[:97] + "..."
        lines.append(f"{date}  {slug}")
        lines.append(f"  [!{kind}] {truncated}")
        lines.append("")
    realisation_count = sum(1 for it in items if it[2] == "REALIZATION")
    reversal_count = sum(1 for it in items if it[2] == "REVERSAL")
    correction_count = sum(1 for it in items if it[2] == "CORRECTION")
    lines.append(
        f"  {len(items)} markers — {realisation_count} realisations, "
        f"{reversal_count} reversals, {correction_count} corrections"
    )
    return "\n".join(lines)


def cmd_markers(args: argparse.Namespace) -> int:
    if not _sources_exist():
        return _missing_sources()
    entries = _parse_sources()
    write = getattr(args, "write", False)
    if write:
        items: list[tuple[str, str, str, str]] = []
        for e in entries:
            degradation = _entry_degradation(e)
            if _entry_is_excluded(e):
                continue
            prefix = f"[DEGRADED: {', '.join(degradation)}] " if degradation else ""
            for r in e["realizations"]:
                items.append((e["date"], e["slug"], "REALIZATION", prefix + r))
            for r in e["reversals"]:
                items.append((e["date"], e["slug"], "REVERSAL", prefix + r))
            for r in e["corrections"]:
                items.append((e["date"], e["slug"], "CORRECTION", prefix + r))
        recent = items[-MARKERS_RECENT_COUNT:] if len(items) > MARKERS_RECENT_COUNT else items
        archived = items[:-MARKERS_RECENT_COUNT] if len(items) > MARKERS_RECENT_COUNT else []

        generated = LOG.parent / "generated"
        generated.mkdir(parents=True, exist_ok=True)
        markers_out = generated / "trail-markers.md"
        markers_out.write_text(_render_markers_page(recent, archived_count=len(archived), is_archive=False), encoding="utf-8")

        archive_out = generated / "trail-markers-archive.md"
        if archived:
            archive_out.write_text(_render_markers_page(archived, archived_count=0, is_archive=True), encoding="utf-8")
            print(f"wrote {markers_out} ({len(recent)} recent markers) and {archive_out} ({len(archived)} archived markers) from {len(entries)} entries")
        else:
            print(f"wrote {markers_out} ({len(recent)} markers, none archived yet) from {len(entries)} entries")
    else:
        output = _render_markers(entries, markdown=False)
        print(output)
    return 0


def cmd_summary(_args: argparse.Namespace) -> int:
    if not _sources_exist():
        return _missing_sources()
    parsed = _parse_sources()
    if not parsed:
        print("(no entries in .acm/audit-trail.md)")
        return 0
    visible = [entry for entry in parsed if not _entry_is_excluded(entry)]
    if not visible:
        print("(no usable records; all entries are rejected, quarantined or unavailable)")
        return 0
    latest = visible[-1]
    entry_lines = list(latest.get("lines") or [])
    while entry_lines and not entry_lines[-1].strip():
        entry_lines.pop()
    if not entry_lines:
        print("(no entries in .acm/audit-trail.md)")
        return 0

    # Print only the isolated visible entry, capped at 80 lines for digest size.
    body = list(entry_lines)
    degradation = _entry_degradation(latest)
    if degradation:
        body = [f"Current entry state: DEGRADED: {', '.join(degradation)}", ""] + body
    if len(body) > 80:
        omitted = len(body) - 80
        body = body[:80] + ["", f"... ({omitted} more lines; see .acm/audit-trail.md)"]
    print("\n".join(body))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="record.py", description="Write and read Record records for the resolved memory scope.")
    p.add_argument("--scope", default=None, help="Named task scope (tasks/<scope>/), or memory-wide derived skills scope (skills/ with --scope skills). Overrides $ACM_SCOPE.")
    p.add_argument("--memory", default=None, help="For work not tied to a repository: the registered memory to use when several are listed.")
    p.add_argument("--path", default=None, help="Path scope for a sub-project, relative to the repository (bound only: paths/<path>/). Combines with --scope.")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_res = sub.add_parser("resolve", help="Print the bound scope path, or why there is none (exit 2 unbound, 3 ambiguous, 4 unavailable).")
    p_res.set_defaults(func=None)

    p_new = sub.add_parser("new", help="Create a record in records/ (bound scope) or append a stub to audit-trail.md (legacy).")
    p_new.add_argument("--slug", required=True, help="Short slug for the entry (e.g. 'v3-redesign').")
    p_new.add_argument("--target", default=None, help="What is being operated on.")
    p_new.add_argument("--skill", default=None, help="Which skill is running (improve | probe).")
    p_new.add_argument("--body-file", default=None, help="Complete record content to accept create-only ('-' reads stdin); bound scopes only.")
    p_new.add_argument("--tools-manifest", default=None, help="Optional approved tools manifest path (acs-tools.json) for - tools: provenance.")
    p_new.add_argument("--tool-definitions", default=None, help="Optional JSON file of active host tool definitions for - tools: provenance.")
    p_new.set_defaults(func=cmd_new)

    p_skills = sub.add_parser("skills", help="Report whether the installed skills match the installer's acs-install.json (exit 1 if changed or unknown).")
    p_skills.add_argument("dir", nargs="?", default=None, help="Installed skills folder (default: $ACS_SKILLS_DIR or ~/.copilot/skills).")
    p_skills.add_argument("--source", default=None, help="Skills clone to compare against (default: the clone this helper runs from; 'none' to skip).")
    p_skills.set_defaults(func=cmd_skills)

    p_tools = sub.add_parser("tools", help="Report whether available tool definitions match acs-tools.json (EAOM LF-15; exit 1 if changed, unapproved, or unknown).")
    p_tools.add_argument("--manifest", default=None, help="Approved tools manifest path (default: $ACS_SKILLS_DIR/acs-tools.json).")
    p_tools.add_argument("--definitions", default=None, help="JSON file of active host tool definitions to verify.")
    p_tools.set_defaults(func=cmd_tools)

    p_sum = sub.add_parser("summary", help="Print the most recent entry as a 60-second digest.")
    p_sum.set_defaults(func=cmd_summary)

    p_hist = sub.add_parser("index", help="Print a per-iteration timeline of all trail entries.")
    p_hist.add_argument("--target", default=None, help="Filter entries by target name (substring match).")
    p_hist.set_defaults(func=cmd_index)

    p_learn = sub.add_parser("markers", help="Extract every [!REALIZATION]/[!REVERSAL] marker — the compact marker extract.")
    p_learn.add_argument("--write", action="store_true", help="Write generated/trail-markers.md (and the archive) instead of printing.")
    p_learn.set_defaults(func=cmd_markers)

    return p


def main(argv: list[str] | None = None) -> int:
    # Ensure UTF-8 output on platforms where the default encoding is not UTF-8
    # (e.g. Windows cp1252 terminals). records contain em-dashes, arrows,
    # and other Unicode characters that cp1252 cannot encode.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.cmd == "skills":
        return cmd_skills(args)
    if args.cmd == "tools":
        return cmd_tools(args)
    global LOG, TARGET
    TARGET, res = _select_target(args.scope or os.environ.get("ACM_SCOPE"), args.path, args.memory)
    if args.func is None:
        if res.status != "bound" or TARGET is None:
            if TARGET is not None:
                _note_legacy(TARGET)
                print(f"{res.status}: {res.reason}", file=sys.stderr)
                return EXIT_CODES.get(res.status, 2)
            return _report_unresolved(res)
        print(TARGET.acm)
        return 0
    if TARGET is None:
        return _report_unresolved(res)
    LOG = TARGET.acm / "audit-trail.md"
    _note_legacy(TARGET)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
