#!/usr/bin/env python3
"""Count the snapshot-only changes kept by the CI runs on main over the last days (DEL-R38, issue #5238).

DEL-R38 builds a mount sandbox only if a further leak is measured. Every CI
test group keeps a ``folder-report-<group>`` artifact: one JSON file listing
each change only the folder snapshot saw, with its path, suspects and commit
(``scripts/folder_report.py``). This script reads those artifacts from the
runs on main of the last N days and prints the number of runs, the number of
changes, and each path with the runs that changed it, worst first.

A run whose artifact is missing or cannot be read counts as unknown, never as
a run with no change (BOX-R6).

    uv run python scripts/snapshot_leaks.py --days 30
    uv run python scripts/snapshot_leaks.py --days 30 --saved reports/

With ``--saved``, each folder under the given one stands for a run and holds
that run's ``folder-report.json`` files, as ``gh run download`` leaves them.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from leak_count import WORKFLOW

from dev_org.foundation.support.gh_token import run_gh


def _gh() -> str:
    """The absolute path of ``gh``, or its bare name when it is not on the path."""
    return shutil.which("gh") or "gh"


#: The artifact name every kept folder report starts with.
ARTIFACT_PREFIX = "folder-report"

#: The file name of one group's folder report.
REPORT_FILENAME = "folder-report.json"

#: The most runs one listing asks GitHub for.
RUN_LIMIT = 1000


@dataclass(frozen=True)
class Run:
    """One run's snapshot-only changes, or None when they are not known."""

    name: str
    changes: list[dict[str, object]] | None


def read_report(path: Path) -> list[dict[str, object]] | None:
    """The changes of one group's folder report, or None when it gave no count."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not isinstance(document, dict) or document.get("count") is None:
        return None
    changes = document.get("changes")
    return [change for change in changes if isinstance(change, dict)] if isinstance(changes, list) else None


def read_run(name: str, folder: Path) -> Run:
    """Every change in one run's reports; unknown when a report is missing or unreadable."""
    files = sorted(folder.rglob(REPORT_FILENAME)) if folder.is_dir() else []
    read = [read_report(file) for file in files]
    if not read or None in read:
        return Run(name, None)
    return Run(name, [change for changes in read if changes is not None for change in changes])


def runs_per_path(runs: list[Run]) -> Counter[str]:
    """How many known runs changed each path."""
    counted: Counter[str] = Counter()
    for run in runs:
        counted.update({str(change.get("path")) for change in run.changes or []})
    return counted


def render(runs: list[Run]) -> str:
    """The runs, the changes, each path worst first, and the runs whose count is unknown."""
    unknown = [run.name for run in runs if run.changes is None]
    changes = sum(len(run.changes or []) for run in runs)
    lines = [f"runs: {len(runs)} ({len(runs) - len(unknown)} read, {len(unknown)} unknown)"]
    lines.append(f"snapshot-only changes: {changes}")
    ranked = sorted(runs_per_path(runs).items(), key=lambda item: (-item[1], item[0]))
    lines += [f"  {seen} runs  {path}" for path, seen in ranked]
    if unknown:
        lines.append(f"unknown, no folder report: {', '.join(unknown)}")
    return "\n".join(lines)


def saved_runs(folder: Path) -> list[Run]:
    """Every run saved as a folder under ``folder``, in name order."""
    return [read_run(entry.name, entry) for entry in sorted(folder.iterdir()) if entry.is_dir()]


def ci_runs(days: int) -> list[Run]:
    """The runs of the checks on main from the last ``days`` days, each with its reports."""
    since = (datetime.now(UTC) - timedelta(days=days)).date().isoformat()
    command = ["run", "list", "--branch", "main", "--workflow", WORKFLOW, "--created", f">={since}"]
    listed = run_gh([_gh(), *command, "--limit", str(RUN_LIMIT), "--json", "databaseId"])
    if listed.returncode != 0:
        raise SystemExit(listed.stderr.strip() or "gh could not list the runs on main")
    ids = [str(run["databaseId"]) for run in json.loads(listed.stdout)]
    with tempfile.TemporaryDirectory() as scratch:
        return [download(run_id, Path(scratch) / run_id) for run_id in ids]


def download(run_id: str, folder: Path) -> Run:
    """One run's folder reports, or an unknown run when they could not be fetched."""
    command = [_gh(), "run", "download", run_id, "--pattern", f"{ARTIFACT_PREFIX}*", "--dir", str(folder)]
    fetched = run_gh(command, timeout=120)
    return read_run(run_id, folder) if fetched.returncode == 0 else Run(run_id, None)


def main(argv: list[str]) -> int:
    """Print the count of snapshot-only changes over the last days of runs on main."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=int, default=30, help="how many days of runs on main to read")
    parser.add_argument("--saved", type=Path, help="read saved runs from this folder instead of CI")
    args = parser.parse_args(argv)
    runs = saved_runs(args.saved) if args.saved else ci_runs(args.days)
    sys.stdout.write(render(runs) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
