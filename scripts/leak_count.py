#!/usr/bin/env python3
"""Count the snapshot-only leaks the last CI runs on main reported (DEL-R38, issue #4987).

DEL-R38 builds a mount sandbox only if a leak is measured. Each test session
writes a report that counts the changes only the folder snapshot saw, with
each path and the tests it suspects (issue #4922). A CI run keeps that report
as an artifact whose name starts with ``leak-report``. This script reads the
artifacts of the last N runs on main and prints the total, then each path with
its tests, the path seen in the most runs first. It ends on one verdict line:
``sandbox: due`` once any run reported a snapshot-only write, ``sandbox: not
due`` when every run was read and none did, and ``sandbox: unknown`` when a
run could not be read and the answer is therefore not known. With ``--json``
the same facts come as one object, the verdict in its ``sandbox`` field.

A run with no artifact is counted from its log instead (issue #5153): every
session report ends on ``live-folder snapshot-only changes: <n>``, and the
checks print that report in their log. Such a run's count has no paths, and
the output names the runs counted this way. A run with neither the artifact
nor that line is counted as unread and named, never as a run with no leak
(BOX-R6).

    uv run python scripts/leak_count.py --runs 20
    uv run python scripts/leak_count.py --runs 3 --saved reports/

With ``--saved``, each folder under the given one stands for a run, newest
name last, and holds that run's report files, or, failing those, its log as
a ``*.log`` file.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from dev_org.gateway.gh_run import run_gh

#: The artifact name every leak report starts with.
ARTIFACT_PREFIX = "leak-report"

#: The workflow whose runs on main keep the report.
WORKFLOW = "checks.yml"

#: What opens the session report's closing count line, as ``tests/live_state_writes.py`` writes it.
TOTAL_LINE = "live-folder snapshot-only changes: "

#: The line that opens the snapshot-only section of a report.
_COUNT_LINE = "snapshot only:"

#: What opens the suspects of one snapshot-only line.
_SUSPECTS = "(suspects: "

#: What opens the note, after the suspects, of the tests that started a non-Python child.
_STARTERS = "  (started a non-Python child: "

#: What opens a command a test started, listed under its snapshot-only change.
_STARTED = "      started: "


@dataclass(frozen=True)
class Run:
    """One run's snapshot-only leaks, or None when it could not be read.

    ``source`` says where the count came from: ``artifact``, ``log`` (only a
    count, in ``logged``, no paths) or ``none`` for an unread run.
    """

    name: str
    leaks: list[tuple[str, list[str]]] | None
    source: str = "none"
    logged: int = 0


@dataclass
class Tally:
    """The leaks of every read run, by path, and the runs that could not be read."""

    total: int = 0
    runs_per_path: Counter[str] = field(default_factory=Counter)
    tests_per_path: dict[str, set[str]] = field(default_factory=dict)
    unread: list[str] = field(default_factory=list)
    from_log: list[tuple[str, int]] = field(default_factory=list)


def parse_report(text: str) -> list[tuple[str, list[str]]]:
    """Each snapshot-only change in one report: its path and its suspect tests."""
    leaks: list[tuple[str, list[str]]] = []
    inside = False
    for line in text.splitlines():
        if line.startswith(_COUNT_LINE):
            inside = True
        elif inside and line.startswith("  - ") and _SUSPECTS in line:
            leaks.append(_leak(line))
        elif inside and line.startswith(_STARTED):
            continue
        else:
            inside = False
    return leaks


def _leak(line: str) -> tuple[str, list[str]]:
    """The path and suspects of one line ``  - <event>  <path>  (suspects: a, b)``."""
    head, _, tail = line.partition(_SUSPECTS)
    path = head.strip()[2:].strip().split("  ", 1)[-1].strip()
    named = tail.split(_STARTERS, 1)[0].rstrip(")").strip()
    tests = [] if named == "no suspect found" else [test.strip() for test in named.split(",")]
    return path, tests


def read_count(text: str | None) -> int | None:
    """The sum of every count line in one log, or None when the log has none."""
    if text is None:
        return None
    found = [_number(line) for line in text.splitlines() if TOTAL_LINE in line]
    numbers = [number for number in found if number is not None]
    return sum(numbers) if numbers else None


def _number(line: str) -> int | None:
    """The number after the count line's opening words, or None when it is not one."""
    word = line.split(TOTAL_LINE, 1)[1].strip()
    return int(word) if word.isdigit() else None


def from_log(name: str, text: str | None) -> Run:
    """One run counted from its log's count line, or an unread run when the log has none."""
    count = read_count(text)
    return Run(name, None) if count is None else Run(name, [], "log", count)


def read_run(name: str, folder: Path) -> Run | None:
    """The leaks in every report file of one run's folder, or None when there is none."""
    files = sorted(folder.rglob("*.txt")) if folder.is_dir() else []
    if not files:
        return None
    leaks = [leak for file in files for leak in parse_report(file.read_text(encoding="utf-8"))]
    return Run(name, leaks, "artifact")


def read_saved(name: str, folder: Path) -> Run:
    """One saved run from its report files, or else from its saved ``*.log`` files."""
    found = read_run(name, folder)
    if found is not None:
        return found
    logs = sorted(folder.glob("*.log")) if folder.is_dir() else []
    return from_log(name, "\n".join(_text(log) or "" for log in logs) if logs else None)


def _text(file: Path) -> str | None:
    """The file's text, or None when it cannot be read."""
    try:
        return file.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return None


def tally(runs: list[Run]) -> Tally:
    """Add up the leaks of the read runs and list the unread ones."""
    result = Tally()
    for run in runs:
        if run.leaks is None:
            result.unread.append(run.name)
            continue
        result.total += len(run.leaks) + run.logged
        if run.source == "log":
            result.from_log.append((run.name, run.logged))
        for path in {path for path, _ in run.leaks}:
            result.runs_per_path[path] += 1
        for path, tests in run.leaks:
            result.tests_per_path.setdefault(path, set()).update(tests)
    return result


def verdict(counted: Tally) -> str:
    """Whether the mount sandbox is due: ``due``, ``not_due`` or ``unknown`` (DEL-R38, BOX-R6).

    One measured leak makes it due even when other runs were unread; with no
    leak, a single unread run leaves the answer unknown, never not due.
    """
    if counted.total:
        return "due"
    return "unknown" if counted.unread else "not_due"


def verdict_line(counted: Tally) -> str:
    """The verdict as the closing line of the printed count."""
    word = verdict(counted)
    if word == "unknown":
        return f"sandbox: unknown ({len(counted.unread)} runs unread)"
    return "sandbox: " + word.replace("_", " ")


def as_json(runs: list[Run]) -> str:
    """The count, each path with its runs and tests, the unread runs and the verdict, as JSON."""
    counted = tally(runs)
    paths = [
        {"path": path, "runs": seen, "tests": sorted(counted.tests_per_path[path])}
        for path, seen in sorted(counted.runs_per_path.items(), key=lambda item: (-item[1], item[0]))
    ]
    report = {
        "leaks": counted.total,
        "runs": len(runs),
        "read": len(runs) - len(counted.unread),
        "paths": paths,
        "unread": counted.unread,
        "sources": {run.name: run.source for run in runs},
        "sandbox": verdict(counted),
    }
    return json.dumps(report, indent=2)


def render(runs: list[Run]) -> str:
    """The total, each path with its tests worst first, the unread runs, and the verdict."""
    counted = tally(runs)
    read = len(runs) - len(counted.unread)
    lines = [f"snapshot-only leaks: {counted.total} in {read} of {len(runs)} runs read"]
    for path, seen in sorted(counted.runs_per_path.items(), key=lambda item: (-item[1], item[0])):
        tests = ", ".join(sorted(counted.tests_per_path[path])) or "no suspect found"
        lines.append(f"  {seen} runs  {path}  (tests: {tests})")
    if counted.from_log:
        lines.append(_from_log_line(counted.from_log))
    if counted.unread:
        lines.append(f"unread, no leak report: {', '.join(counted.unread)}")
    lines.append(verdict_line(counted))
    return "\n".join(lines)


def _from_log_line(logged: list[tuple[str, int]]) -> str:
    """The runs counted from their log line, each with its count, since they have no paths."""
    named = ", ".join(f"{name} ({count})" for name, count in logged)
    return f"counted from the log line, no leak report: {named}"


def saved_runs(folder: Path, count: int) -> list[Run]:
    """The last ``count`` runs saved as folders under ``folder``, newest name last."""
    names = sorted(entry.name for entry in folder.iterdir() if entry.is_dir())
    return [read_saved(name, folder / name) for name in names[-count:]]


def ci_runs(count: int) -> list[Run]:
    """The last ``count`` runs of the checks on main, each with its downloaded reports."""
    command = ["run", "list", "--branch", "main", "--workflow", WORKFLOW, "--limit", str(count)]
    listed = run_gh([_gh(), *command, "--json", "databaseId"])
    if listed.returncode != 0:
        raise SystemExit(listed.stderr.strip() or "gh could not list the runs on main")
    ids = [str(run["databaseId"]) for run in json.loads(listed.stdout)]
    with tempfile.TemporaryDirectory() as scratch:
        return [download(run_id, Path(scratch) / run_id) for run_id in ids]


def _gh() -> str:
    """The absolute path of ``gh``, or its bare name when it is not on the path."""
    return shutil.which("gh") or "gh"


def download(run_id: str, folder: Path) -> Run:
    """One run's reports, else its log's count line, else an unread run."""
    pattern = f"{ARTIFACT_PREFIX}*"
    fetched = run_gh(
        [_gh(), "run", "download", run_id, "--pattern", pattern, "--dir", str(folder)], timeout=120
    )
    found = read_run(run_id, folder) if fetched.returncode == 0 else None
    return found if found is not None else from_log(run_id, _log(run_id))


def _log(run_id: str) -> str | None:
    """One run's log, or None when it could not be fetched."""
    fetched = run_gh([_gh(), "run", "view", run_id, "--log"], timeout=120)
    return fetched.stdout if fetched.returncode == 0 else None


def main(argv: list[str]) -> int:
    """Print the count of snapshot-only leaks over the last runs."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=10, help="how many of the last runs on main to read")
    parser.add_argument("--saved", type=Path, help="read saved runs from this folder instead of CI")
    parser.add_argument("--json", action="store_true", help="print the count and verdict as JSON")
    args = parser.parse_args(argv)
    runs = saved_runs(args.saved, args.runs) if args.saved else ci_runs(args.runs)
    sys.stdout.write((as_json(runs) if args.json else render(runs)) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
