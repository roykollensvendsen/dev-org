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

    gh run download <run-id> --pattern 'leak-report*' --dir reports/<run-id>
    uv run python scripts/leak_tally.py reports/
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from leak_count import Run, parse_report, read_run, tally

#: How many suspects each path names, the most often named first.
TOP_SUSPECTS = 3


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


def main(argv: list[str] | None = None) -> int:
    """Print the tally of the reports in the given folder."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, help="the folder holding one entry per run")
    args = parser.parse_args(argv)
    sys.stdout.write(render(runs_in(args.folder)) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
