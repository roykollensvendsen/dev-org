#!/usr/bin/env python3
"""Add up the snapshot-only changes in a folder of kept session reports (DEL-R38, issue #5048).

DEL-R38 builds a mount sandbox only if a further leak is measured. Every CI
test group keeps its session reports as an artifact named ``leak-report-<group>``.
Download some runs' artifacts into one folder and this script prints, for each
changed path, how many runs changed it and the suspect tests named most often.
With no change it prints ``no leak seen in N runs``.

Each entry directly under the folder is one run: a report file on its own, or
a folder whose report files together make the run (as ``gh run download``
leaves them). A folder with no report in it is named as unread, never counted
as a run without a leak (BOX-R6).

With ``--by-day`` (issue #5024, folded in here by issue #5152) the script
reads every session report under the folder and prints one line per day: the
runs, the snapshot-only changes, and each change's path with its suspects. A
report that cannot be read is named and counted as unreadable, never as a run
with no change. The output ends with the verdict DEL-R38 asks for: ``sandbox
not due``, ``sandbox due: <n> changes on <days> days``, or unknown when a
report could not be read. ``--fixed`` names leaks a replay traced to one test
whose fix has merged, so they stop counting; ``--json`` prints the same counts
as one ``dev-org.snapshot-leaks.v1`` object.

    gh run download <run-id> --pattern 'leak-report*' --dir reports/<run-id>
    uv run python scripts/leak_tally.py reports/
    uv run python scripts/leak_tally.py --by-day reports/ [--json] [--fixed fixed.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from leak_count import Run, parse_report, read_run, tally

#: How many suspects each path names, the most often named first.
TOP_SUSPECTS = 3

#: The session report's file name, as ``tests/live_state_writes.py`` writes it.
REPORT_FILENAME = "operator-folder-writes.txt"

#: What opens the report's line naming the day the session ran.
DATE_LINE = "session date: "

#: What opens the report's count of snapshot-only changes.
COUNT_LINE = "snapshot only: "

#: The schema of the ``--by-day --json`` object.
SCHEMA = "dev-org.snapshot-leaks.v1"


def runs_in(folder: Path) -> list[Run]:
    """Every run under ``folder``: a report file alone, or a folder of report files."""
    runs: list[Run] = []
    for entry in sorted(folder.iterdir()):
        if entry.is_dir():
            runs.append(read_run(entry.name, entry))
        elif entry.suffix == ".txt":
            runs.append(Run(entry.name, parse_report(entry.read_text(encoding="utf-8"))))
    return runs


def suspects_per_path(runs: list[Run]) -> dict[str, Counter[str]]:
    """How often each test was named as a suspect of each path, over every read run."""
    named: dict[str, Counter[str]] = {}
    for run in runs:
        for path, tests in run.leaks or []:
            named.setdefault(path, Counter()).update(tests)
    return named


def _suspects(counted: Counter[str]) -> str:
    """The most often named suspects of one path, with their counts."""
    top = counted.most_common(TOP_SUSPECTS)
    return ", ".join(f"{test} ({times})" for test, times in top) or "no suspect found"


def render(runs: list[Run]) -> str:
    """One line per changed path, the most often changed first, or the no-leak line."""
    counted = tally(runs)
    read = len(runs) - len(counted.unread)
    named = suspects_per_path(runs)
    order = sorted(counted.runs_per_path.items(), key=lambda item: (-item[1], item[0]))
    lines = [
        f"{path}: changed in {seen} of {read} runs; suspects: {_suspects(named[path])}"
        for path, seen in order
    ]
    if not lines:
        lines.append(f"no leak seen in {read} runs")
    if counted.unread:
        lines.append(f"unread, no report: {', '.join(counted.unread)}")
    return "\n".join(lines)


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
class DayCount:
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


def read_fixed(path: Path | None) -> set[tuple[str, str]]:
    """The (path, test) pairs of leaks a replay traced to one test whose fix has merged.

    The file is a JSON list of ``{"path": ..., "test": ...}`` objects.
    """
    if path is None:
        return set()
    entries = json.loads(path.read_text(encoding="utf-8"))
    return {(entry["path"], entry["test"]) for entry in entries}


def _is_fixed(change: tuple[str, list[str]], fixed: set[tuple[str, str]]) -> bool:
    """Whether the change was traced to exactly one test and that test's fix is listed."""
    path, tests = change
    return len(tests) == 1 and (path, tests[0]) in fixed


def count_by_day(folder: Path, fixed: set[tuple[str, str]] | None = None) -> DayCount:
    """Add up every report under ``folder`` by day, leaving fixed leaks out, and name the unreadable ones."""
    fixed = fixed or set()
    result = DayCount()
    for path in sorted(folder.rglob(REPORT_FILENAME)):
        report = read_report(path)
        if report is None:
            result.unreadable.append(str(path))
            continue
        day = result.days.setdefault(report.day, Day())
        day.runs += 1
        day.changes += [change for change in report.changes if not _is_fixed(change, fixed)]
    return result


def day_verdict(counted: DayCount) -> str | None:
    """Whether the mount sandbox is due, or None when a report could not be read."""
    if counted.unreadable:
        return None
    leaky = [day for day in counted.days.values() if day.changes]
    if not leaky:
        return "sandbox not due"
    changes = sum(len(day.changes) for day in leaky)
    return f"sandbox due: {changes} changes on {len(leaky)} days"


def render_by_day(counted: DayCount) -> str:
    """One line per day with its runs and changes, each change below it, then the unreadable reports."""
    lines: list[str] = []
    for name, day in sorted(counted.days.items()):
        lines.append(f"{name}  runs: {day.runs}  snapshot-only changes: {len(day.changes)}")
        lines += [f"  {path}  (suspects: {_day_suspects(tests)})" for path, tests in day.changes]
    lines += [f"unreadable: {path}" for path in counted.unreadable]
    lines.append(f"unreadable reports: {len(counted.unreadable)}")
    lines.append(day_verdict(counted) or "sandbox verdict unknown: a report could not be read")
    return "\n".join(lines)


def _day_suspects(tests: list[str]) -> str:
    """The suspect tests of one change, or that none was found."""
    return ", ".join(tests) or "no suspect found"


def by_day_json(counted: DayCount) -> str:
    """The per-day counts as one ``dev-org.snapshot-leaks.v1`` object."""
    days = [
        {
            "day": name,
            "runs": day.runs,
            "changes": len(day.changes),
            "paths": [{"path": path, "suspects": tests} for path, tests in day.changes],
        }
        for name, day in sorted(counted.days.items())
    ]
    unreadable = counted.unreadable
    document = {"schema": SCHEMA, "days": days, "unreadable": unreadable, "verdict": day_verdict(counted)}
    return json.dumps(document, indent=2)


def _by_day(args: argparse.Namespace) -> str:
    """The per-day output the arguments ask for, as text or as JSON."""
    counted = count_by_day(args.folder, read_fixed(args.fixed))
    return by_day_json(counted) if args.json else render_by_day(counted)


def main(argv: list[str] | None = None) -> int:
    """Print the tally of the reports in the given folder, per path or with ``--by-day`` per day."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, help="the folder holding one entry per run")
    parser.add_argument("--by-day", action="store_true", help="count the session reports per day instead")
    parser.add_argument("--json", action="store_true", help="with --by-day, print the counts as JSON")
    parser.add_argument("--fixed", type=Path, help="with --by-day, a JSON list of fixed leaks to leave out")
    args = parser.parse_args(argv)
    if (args.json or args.fixed) and not args.by_day:
        parser.error("--json and --fixed go with --by-day")
    output = _by_day(args) if args.by_day else render(runs_in(args.folder))
    sys.stdout.write(output + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
