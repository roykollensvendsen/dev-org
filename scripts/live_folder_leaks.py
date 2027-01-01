#!/usr/bin/env python3
"""Count, per CI run on main, the live-folder changes only the folder snapshot saw (issue #5044).

DEL-R38 builds a mount sandbox only if a further leak is measured. Every test
session report ends on one line a program can read,
``live-folder snapshot-only changes: <n>``, and the checks print that report
in their log. This script reads that line from the logs of the last N runs of
the checks on main and prints the count of each run and the total. A run whose
log cannot be read, or holds no such line, is printed as unreadable and never
counted as 0.

    uv run python scripts/live_folder_leaks.py --runs 20
    uv run python scripts/live_folder_leaks.py --runs 3 --saved logs/

With ``--saved``, each file in the given folder is one run's log, newest name last.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from dev_org.foundation.support.gh_token import run_gh

#: What opens the session report's closing line, as ``tests/live_state_writes.py`` writes it.
TOTAL_LINE = "live-folder snapshot-only changes: "

#: The workflow whose runs on main print the report.
WORKFLOW = "checks.yml"


@dataclass(frozen=True)
class Run:
    """One run's count, or None when its log could not be read."""

    name: str
    count: int | None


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


def render(runs: list[Run]) -> str:
    """One line per run, then the total over the runs that were read."""
    lines = [f"{run.name}  {'unreadable' if run.count is None else run.count}" for run in runs]
    read = [run.count for run in runs if run.count is not None]
    lines.append(f"total: {sum(read)} in {len(read)} of {len(runs)} runs read")
    return "\n".join(lines)


def saved_runs(folder: Path, count: int) -> list[Run]:
    """The last ``count`` run logs saved as files in ``folder``, newest name last."""
    files = sorted(entry for entry in folder.iterdir() if entry.is_file())[-count:]
    return [Run(file.name, read_count(_text(file))) for file in files]


def _text(file: Path) -> str | None:
    """The file's text, or None when it cannot be read."""
    try:
        return file.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return None


def ci_runs(count: int) -> list[Run]:
    """The last ``count`` runs of the checks on main, each with the count its log gives."""
    command = ["run", "list", "--branch", "main", "--workflow", WORKFLOW, "--limit", str(count)]
    listed = run_gh([_gh(), *command, "--json", "databaseId"])
    if listed.returncode != 0:
        raise SystemExit(listed.stderr.strip() or "gh could not list the runs on main")
    ids = [str(run["databaseId"]) for run in json.loads(listed.stdout)]
    return [Run(run_id, read_count(_log(run_id))) for run_id in ids]


def _gh() -> str:
    """The absolute path of ``gh``, or its bare name when it is not on the path."""
    return shutil.which("gh") or "gh"


def _log(run_id: str) -> str | None:
    """One run's log, or None when it could not be fetched."""
    fetched = run_gh([_gh(), "run", "view", run_id, "--log"], timeout=120)
    return fetched.stdout if fetched.returncode == 0 else None


def main(argv: list[str]) -> int:
    """Print the count of snapshot-only live-folder changes per run and in total."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=10, help="how many of the last runs on main to read")
    parser.add_argument("--saved", type=Path, help="read saved run logs from this folder instead of CI")
    args = parser.parse_args(argv)
    runs = saved_runs(args.saved, args.runs) if args.saved else ci_runs(args.runs)
    sys.stdout.write(render(runs) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
