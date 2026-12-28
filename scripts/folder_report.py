#!/usr/bin/env python3
"""Gather one CI test group's folder-change count into ``folder-report.json`` (DEL-R38, issue #5175).

DEL-R38 builds a mount sandbox only once a write by a non-Python child is
measured, and such a write is seen only by the folder snapshot. Every pytest
session writes a report of the changes only the snapshot saw. This script
finds the reports one CI test group left on the runner, writes their count,
paths, suspect tests and the tested commit to one ``dev-org.folder-report.v1``
JSON file that CI keeps for three months (issue #5238), and adds a few lines
to the run's summary:

- a count of 0 is one plain line;
- a count above 0 is one warning naming each path and its suspect tests;
- no report found is ``folder report: not written``, never a count of 0 (BOX-R6),
  and reports that cannot be read give no count either.

The script always exits 0: the report informs, it never changes the job's verdict.

    uv run python scripts/folder_report.py --root /tmp --out .devorg/folder-report.json \
        --summary "$GITHUB_STEP_SUMMARY" --commit "$GITHUB_SHA"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from leak_tally import REPORT_FILENAME, read_report

#: The schema of the JSON file this script writes.
SCHEMA = "dev-org.folder-report.v1"

#: Where under the runner's temporary folder each pytest session leaves its report:
#: the session's own folder, or one folder per worker. A test's own folder deeper
#: down holds made-up reports and is never read.
PATTERNS = (
    f"pytest-of-*/pytest-[0-9]*/{REPORT_FILENAME}",
    f"pytest-of-*/pytest-[0-9]*/popen-gw*/{REPORT_FILENAME}",
)

#: The summary line for a group whose sessions left no report.
NOT_WRITTEN = "folder report: not written"

#: The summary line for a group whose every report could not be read.
UNREADABLE = "folder report: unreadable, no count"


def find_reports(root: Path) -> list[Path]:
    """Every session report one test group left under ``root``, in name order."""
    return sorted({path for pattern in PATTERNS for path in root.glob(pattern)})


def build(reports: list[Path], commit: str = "") -> dict[str, object]:
    """The JSON document for these reports; its count is None when none could be read.

    Each change names the ``commit`` the run tested, so a leak kept from many
    runs can be traced to the code that made it (issue #5238).
    """
    changes: list[dict[str, object]] = []
    unreadable: list[str] = []
    read = 0
    for path in reports:
        report = read_report(path)
        if report is None:
            unreadable.append(str(path))
            continue
        read += 1
        changes += [
            {"path": changed, "suspects": tests, "commit": commit} for changed, tests in report.changes
        ]
    return {
        "schema": SCHEMA,
        "commit": commit,
        "count": len(changes) if read else None,
        "changes": changes,
        "reports": [str(path) for path in reports],
        "unreadable": unreadable,
    }


def summary(document: dict[str, object]) -> str:
    """The run summary's lines for one document: the count, a warning, or not written."""
    count = document["count"]
    unreadable = [f"- unreadable report: `{path}`" for path in _strings(document["unreadable"])]
    if count is None:
        return "\n".join([UNREADABLE if unreadable else NOT_WRITTEN, *unreadable])
    if count == 0:
        return "\n".join(["folder report: 0 changes only the folder snapshot saw", *unreadable])
    lines = [f"> [!WARNING]\n> folder report: {count} changes only the folder snapshot saw"]
    lines += [_change_line(change) for change in _changes(document["changes"])]
    return "\n".join([*lines, *unreadable])


def _change_line(change: dict[str, object]) -> str:
    """One warning line naming a changed path and its suspect tests."""
    suspects = ", ".join(f"`{test}`" for test in _strings(change["suspects"])) or "no suspect found"
    return f"> - `{change['path']}` (suspects: {suspects})"


def _strings(value: object) -> list[str]:
    """The value as a list of strings, as the document stores its lists."""
    return [str(item) for item in value] if isinstance(value, list) else []


def _changes(value: object) -> list[dict[str, object]]:
    """The document's changes, as the dictionaries ``build`` made."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def main(argv: list[str] | None = None) -> int:
    """Write the JSON file and, when asked, append the summary lines; always succeed."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, required=True, help="the folder pytest keeps its sessions in")
    parser.add_argument("--out", type=Path, required=True, help="where to write folder-report.json")
    parser.add_argument("--summary", type=Path, help="the run summary file to append to")
    parser.add_argument("--commit", default="", help="the commit the run tested, kept on each change")
    args = parser.parse_args(argv)
    document = build(find_reports(args.root), args.commit)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    text = summary(document) + "\n"
    sys.stdout.write(text)
    if args.summary is not None:
        with args.summary.open("a", encoding="utf-8") as handle:
            handle.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
