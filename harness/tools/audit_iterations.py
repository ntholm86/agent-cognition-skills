#!/usr/bin/env python3
"""Audit iteration-count claims against the evidence retained in this repository."""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path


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
REQUIRED_SECTIONS = {
    "interpretation": re.compile(r"(?mi)^###\s+.*interpret"),
    "examination": re.compile(r"(?mi)^###\s+.*examin"),
    "decision": re.compile(r"(?mi)^###\s+.*decision"),
    "prediction": re.compile(r"(?mi)^###\s+.*predict"),
    "action": re.compile(r"(?mi)^###\s+.*action"),
    "reflection": re.compile(r"(?mi)^###\s+.*reflect"),
}
EXTERNAL_HEADINGS = {
    "external-proof-vectorium-improve-run",
    "external-proof-vectorium-retrospect",
    "implement-scale-gap-in-acm-spec-repo",
}
INDEPENDENT_RECEIPT = re.compile(
    r"(?mi)^-\s+independent-evidence-state:\s*(active|receipt-backed)\b"
)
CHECKPOINT_LINK = re.compile(
    r"(?mi)^-\s+completes:\s+\S+|checkpoint.*(?:before|prior)"
)


def parse_entries(text: str) -> list[dict]:
    """Grade each entry of record.py's shared entry model.

    `todo_markers` means an unfilled stub placeholder as record.py defines it;
    prose that mentions TODO does not count.
    """
    entries = []
    for index, entry in enumerate(RECORD_TOOL.parse_entries(text)):
        body = "\n".join(entry["lines"])
        heading = entry["lines"][0][2:].strip() if entry["lines"] else ""
        headings = set(re.findall(r"(?mi)^###\s+(.+?)\s*$", body))
        sections = [
            name for name, pattern in REQUIRED_SECTIONS.items()
            if pattern.search(body)
        ]
        target_match = re.search(r"(?mi)^-\s+target:\s*(.+)$", body)
        skill_match = re.search(r"(?mi)^-\s+skill:\s*(.+)$", body)
        target = target_match.group(1).strip() if target_match else ""
        skill = skill_match.group(1).strip() if skill_match else ""
        external = any(marker in heading.lower() for marker in EXTERNAL_HEADINGS)
        todo = RECORD_TOOL.unfilled_placeholder(entry) is not None
        if len(sections) == len(REQUIRED_SECTIONS) and not todo:
            record_quality = "full-procedure-record"
        elif sections:
            record_quality = "partial-procedure-record"
        else:
            record_quality = "insufficient-procedure-record"
        entries.append({
            "ordinal": index + 1,
            "heading": heading,
            "target": target,
            "skill": skill,
            "external_primary": external,
            "sections_present": sections,
            "section_count": len(sections),
            "todo_markers": todo,
            "checkpoint_link_evidence": bool(CHECKPOINT_LINK.search(body)),
            "independent_receipt_evidence": bool(INDEPENDENT_RECEIPT.search(body)),
            "record_quality": record_quality,
            "headings": sorted(headings),
        })
    return entries


def summarize(entries: list[dict], *, details: bool = False) -> dict:
    v3_377_snapshot = entries[:291]
    v3_314_snapshot = entries[:294]
    return {
        "source": ".acm/audit-trail.md",
        "parsed_entries": len(entries),
        "claims": {
            "documented_self_targeted_runs_2026_08_20": 377,
            "previously_slug_classified_self_improvement": 314,
            "pre_v3_self_targeted_events": 89,
            "v3_entries_used_for_377_arithmetic": len(v3_377_snapshot),
            "v3_entries_used_for_previous_314_arithmetic": len(v3_314_snapshot),
            "capability_classification_denominator": 294 - 3 + 89,
            "arithmetic_consistency": (
                len(v3_377_snapshot) - 3 + 89 == 377
                and len(v3_314_snapshot) - 3 + 89 == 380
                and 380 - 6 - 1 - 32 - 27 == 314
            ),
            "claim_denominators_aligned": 377 == 294 - 3 + 89,
        },
        "v3_snapshot_for_377": audit_subset(v3_377_snapshot, details=details),
        "v3_snapshot_for_314": audit_subset(v3_314_snapshot, details=details),
        "current_trail": audit_subset(entries, details=details),
    }


def audit_subset(entries: list[dict], *, details: bool = False) -> dict:
    external = [entry for entry in entries if entry["external_primary"]]
    self_targeted = [entry for entry in entries if not entry["external_primary"]]
    qualities = {}
    for entry in self_targeted:
        qualities[entry["record_quality"]] = qualities.get(entry["record_quality"], 0) + 1
    result = {
        "entries": len(entries),
        "external_primary": len(external),
        "self_targeted_candidates": len(self_targeted),
        "record_quality": qualities,
        "full_procedure_records_with_todo": sum(
            entry["section_count"] == len(REQUIRED_SECTIONS) and entry["todo_markers"]
            for entry in self_targeted
        ),
        "checkpoint_link_evidence": sum(
            entry["checkpoint_link_evidence"] for entry in self_targeted
        ),
        "independent_receipt_evidence": sum(
            entry["independent_receipt_evidence"] for entry in self_targeted
        ),
        "independently_receipted_full_procedure_runs": sum(
            entry["record_quality"] == "full-procedure-record"
            and "improve" in entry["skill"].lower()
            and entry["checkpoint_link_evidence"]
            and entry["independent_receipt_evidence"]
            for entry in self_targeted
        ),
    }
    gaps = [
            {
                "ordinal": entry["ordinal"],
                "heading": entry["heading"],
                "quality": entry["record_quality"],
                "missing_sections": sorted(set(REQUIRED_SECTIONS) - set(entry["sections_present"])),
                "todo_markers": entry["todo_markers"],
                "checkpoint_link_evidence": entry["checkpoint_link_evidence"],
                "independent_receipt_evidence": entry["independent_receipt_evidence"],
            }
            for entry in self_targeted
            if entry["record_quality"] != "full-procedure-record"
            or not entry["checkpoint_link_evidence"]
            or not entry["independent_receipt_evidence"]
        ]
    result["procedure_gap_count"] = len(gaps)
    if details:
        result["procedure_gaps"] = gaps
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--trail",
        type=Path,
        default=Path(".acm/audit-trail.md"),
        help="legacy trail to audit",
    )
    parser.add_argument("--write", type=Path, help="write the JSON report")
    parser.add_argument(
        "--details",
        action="store_true",
        help="include per-entry procedure gaps in the JSON report",
    )
    args = parser.parse_args()
    entries = parse_entries(args.trail.read_text(encoding="utf-8-sig"))
    report = json.dumps(
        summarize(entries, details=args.details), indent=2, ensure_ascii=False
    ) + "\n"
    if args.write:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(report, encoding="utf-8")
    else:
        print(report, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
