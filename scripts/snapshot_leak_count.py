#!/usr/bin/env python3
"""Count the snapshot-only changes in saved session reports, by day (DEL-R38, issue #5024).

DEL-R38 builds a mount sandbox only if a further leak is measured. Every test
session writes a report that counts the changes only the folder snapshot saw,
with each path and the tests it suspects (issue #4922), and names the day it
ran. Local checks and CI leave these reports behind; this script reads every
one under a folder and prints one line per day: the runs, the snapshot-only
changes, and each change's path with its suspects. A week of these lines is
the number the sandbox decision rests on.

A report that cannot be read is named on its own line and counted as
unreadable, never as a run with no change. With ``--json`` the same counts
come as one ``dev-org.snapshot-leaks.v1`` object.

    uv run python scripts/snapshot_leak_count.py <folder>
    uv run python scripts/snapshot_leak_count.py <folder> --json

With ``--lesson`` it prints, as JSON, what the sandbox watch of
``dev_org.core.flow.sandbox_due`` decides for these days (issue #5062): a
new lesson, a comment on the open one named by ``--issues``, or ``null``.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from leak_count import parse_report

from dev_org.core.flow import sandbox_due

#: The session report's file name, as ``tests/live_state_writes.py`` writes it.
REPORT_FILENAME = "operator-folder-writes.txt"

#: What opens the report's line naming the day the session ran.
DATE_LINE = "session date: "

#: What opens the report's count of snapshot-only changes.
COUNT_LINE = "snapshot only: "

#: The schema of the ``--json`` object.
SCHEMA = "dev-org.snapshot-leaks.v1"


@dataclass(frozen=True)
class Report:
    """One read report: the day it ran and each snapshot-only change with its suspects."""

    day: str
    changes: list[tuple[str, list[str]]]


@dataclass
class Day:
    """The runs of one day and every snapshot-only change they reported."""

    runs: int = 0
    changes: list[tuple[str, list[str]]] = field(default_factory=list)


@dataclass
class Count:
    """The reports added up by day, and the reports that could not be read."""

    days: dict[str, Day] = field(default_factory=dict)
    unreadable: list[str] = field(default_factory=list)


def read_report(path: Path) -> Report | None:
    """The report at ``path``, or None when it cannot be read or does not add up."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return None
    stated = _stated_count(text)
    changes = parse_report(text)
    if stated is None or stated != len(changes):
        return None
    return Report(_day(text, path), changes)


def _stated_count(text: str) -> int | None:
    """The number on the report's ``snapshot only: <n> changes`` line, or None without one."""
    for line in text.splitlines():
        if line.startswith(COUNT_LINE):
            word = line[len(COUNT_LINE) :].split(" ", 1)[0]
            return int(word) if word.isdigit() else None
    return None


def _day(text: str, path: Path) -> str:
    """The day the report names, or the day its file was last written for an older report."""
    for line in text.splitlines():
        if line.startswith(DATE_LINE):
            return line[len(DATE_LINE) :].strip()
    return datetime.fromtimestamp(path.stat().st_mtime, UTC).date().isoformat()


def count(folder: Path) -> Count:
    """Add up every report under ``folder`` by day, and name the unreadable ones."""
    result = Count()
    for path in sorted(folder.rglob(REPORT_FILENAME)):
        report = read_report(path)
        if report is None:
            result.unreadable.append(str(path))
            continue
        day = result.days.setdefault(report.day, Day())
        day.runs += 1
        day.changes += report.changes
    return result


def render(counted: Count) -> str:
    """One line per day with its runs and changes, each change below it, then the unreadable reports."""
    lines: list[str] = []
    for name, day in sorted(counted.days.items()):
        lines.append(f"{name}  runs: {day.runs}  snapshot-only changes: {len(day.changes)}")
        lines += [f"  {path}  (suspects: {_suspects(tests)})" for path, tests in day.changes]
    lines += [f"unreadable: {path}" for path in counted.unreadable]
    lines.append(f"unreadable reports: {len(counted.unreadable)}")
    return "\n".join(lines)


def _suspects(tests: list[str]) -> str:
    """The suspect tests of one change, or that none was found."""
    return ", ".join(tests) or "no suspect found"


def as_json(counted: Count) -> str:
    """The same counts as one ``dev-org.snapshot-leaks.v1`` object."""
    days = [
        {
            "day": name,
            "runs": day.runs,
            "changes": len(day.changes),
            "paths": [{"path": path, "suspects": tests} for path, tests in day.changes],
        }
        for name, day in sorted(counted.days.items())
    ]
    return json.dumps({"schema": SCHEMA, "days": days, "unreadable": counted.unreadable}, indent=2)


def lesson(counted: Count, issues: Path | None) -> str:
    """The sandbox watch's decision for these days, as JSON; ``issues`` holds the open issues."""
    days = json.loads(as_json(counted))["days"]
    open_issues = json.loads(issues.read_text(encoding="utf-8")) if issues else []
    today = datetime.now(UTC).date()
    return json.dumps(sandbox_due.decide(days, open_issues, today), indent=2)


def _output(counted: Count, args: argparse.Namespace) -> str:
    """The text the chosen option asks for."""
    if args.lesson:
        return lesson(counted, args.issues)
    return as_json(counted) if args.json else render(counted)


def main(argv: list[str]) -> int:
    """Print the count of snapshot-only changes by day for the reports under a folder."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, help="the folder whose session reports to read")
    parser.add_argument("--json", action="store_true", help="print the counts as one JSON object")
    parser.add_argument("--lesson", action="store_true", help="print the sandbox lesson decision")
    parser.add_argument("--issues", type=Path, help="a JSON list of the open issues, for --lesson")
    args = parser.parse_args(argv)
    sys.stdout.write(_output(count(args.folder), args) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
