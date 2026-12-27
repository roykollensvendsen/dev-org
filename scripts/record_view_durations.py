#!/usr/bin/env python3
"""Measure the terminal view's tests that have no recorded time (issue #5208).

The view's tests are held under a ceiling on their summed time, read from the
committed ``.test_durations`` file; a view test with no entry there is counted
at a guessed 3.0 s (``tests/test_tui_suite_time.py``). A delivery that adds a
quick view test would cross the ceiling on that guess alone. This script runs
those untimed tests once, on one process, and writes their measured times into
the file. It never changes an entry that is already there.

Usage: ``uv run python scripts/record_view_durations.py`` from the repository
root, then commit ``.test_durations``. Name test ids to measure only those;
``--root`` points at another checkout.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))

import ci_durations
from _view_test_ids import untimed_ids, view_test_ids

ROOT = Path(__file__).resolve().parent.parent
COMMAND = "uv run python scripts/record_view_durations.py"


def untimed_view_tests(root: Path, durations: dict[str, float]) -> list[str]:
    """The view tests ``durations`` has no time for, by the folders the view's module file lists."""
    return untimed_ids(durations, view_test_ids(root, list(ci_durations.view_test_prefixes(root))))


def measure(root: Path, ids: list[str]) -> tuple[int, dict[str, float]]:
    """Run ``ids`` once on one process; pytest's exit code and the time of each case."""
    with tempfile.TemporaryDirectory() as scratch:
        junit = Path(scratch) / "junit.xml"
        options = ["-q", "-n", "0", "-p", "no:randomly", f"--rootdir={root}", f"--junitxml={junit}"]
        command = [sys.executable, "-m", "pytest", *options, *ids]
        code = subprocess.run(command, cwd=root, check=False).returncode
        times = ci_durations.joined_durations([junit], root) if junit.is_file() else {}
    return code, times


def merged(old: dict[str, float], measured: dict[str, float], ids: list[str]) -> dict[str, float]:
    """``old`` with the measured times of ``ids`` added; an entry already in ``old`` stays as it is."""
    wanted = set(ids)
    fresh = {name: time for name, time in measured.items() if name not in old}
    added = {name: time for name, time in fresh.items() if name.split("[", 1)[0] in wanted}
    return {**old, **added}


def record(root: Path, ids: list[str] | None = None) -> tuple[int, list[str]]:
    """Measure ``ids`` (the untimed view tests when None) into ``root``'s file; exit code and names added."""
    path = root / ci_durations.DURATIONS
    old = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    wanted = untimed_view_tests(root, old) if ids is None else ids
    if not wanted:
        return 0, []
    code, measured = measure(root, wanted)
    new = merged(old, measured, wanted)
    path.write_text(json.dumps(new, sort_keys=True, indent=4) + "\n", encoding="utf-8")
    return code, sorted(set(new) - set(old))


def main(argv: list[str]) -> int:
    """Record the times, say which tests got one, and pass on pytest's exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("ids", nargs="*", help="test ids to measure; every untimed view test when none")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    code, added = record(args.root.resolve(), args.ids or None)
    for name in added:
        sys.stdout.write(f"recorded {name}\n")
    sys.stdout.write(f"{len(added)} new time(s) in {ci_durations.DURATIONS}\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
