#!/usr/bin/env python3
"""Run each test file alone and list those that fail (issue #4923, DEL-R66).

A test file that passes only because another file ran first in the same
process hides in the shuffled, parallel suite until the random order shows
it. Running every file in a pytest process of its own shows it every time,
and names the file.

Usage, from the repository root::

    uv run python scripts/tests_alone.py                   # every tests/test_*.py
    uv run python scripts/tests_alone.py --files tests/test_a.py tests/test_b.py
    uv run python scripts/tests_alone.py --jobs 8          # eight files at a time

It prints one line for each file that fails, with its first error line, then
``<n> of <m> files fail alone``. It exits 1 when any file fails, else 0.
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
#: One file may take this long before it counts as failing.
TIMEOUT_SECONDS = 900
#: pytest's exit codes for "all passed" and "no tests collected".
PASSING_CODES = (0, 5)


@dataclass(frozen=True)
class Outcome:
    """How one test file did when it ran alone."""

    path: Path
    failed: bool
    first_error: str = ""


def find_test_files(root: Path) -> list[Path]:
    """Every ``tests/test_*.py`` file under ``root``, in name order."""
    return sorted((root / "tests").glob("test_*.py"))


def first_error_line(output: str) -> str:
    """The first ``E`` line pytest printed, or its last line when there is none."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    errors = [line for line in lines if line.startswith("E ")]
    if errors:
        return errors[0][2:].strip()
    return lines[-1] if lines else "no output"


def run_alone(path: Path, root: Path) -> Outcome:
    """Run one test file in a pytest process of its own, in a fixed order, without a cache.

    The file reaches pytest through ``PYTEST_ADDOPTS``, so the command itself
    is fixed text and the interpreter is the one on ``PATH``, which ``uv run``
    puts first.
    """
    env = {**os.environ, "PYTEST_ADDOPTS": shlex.quote(str(path))}
    try:
        done = subprocess.run(
            ["/usr/bin/env", "python", "-m", "pytest", "-qx", "-p", "no:randomly", "-p", "no:cacheprovider"],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return Outcome(path, failed=True, first_error=f"timed out after {TIMEOUT_SECONDS} s")
    if done.returncode in PASSING_CODES:
        return Outcome(path, failed=False)
    return Outcome(path, failed=True, first_error=first_error_line(done.stdout + done.stderr))


def run_all(paths: list[Path], root: Path, jobs: int) -> list[Outcome]:
    """Run every file alone, ``jobs`` processes at a time, in the order given."""
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        return list(pool.map(lambda path: run_alone(path, root), paths))


def report(outcomes: list[Outcome], root: Path) -> list[str]:
    """One line for each failing file, then the total line."""
    failing = [outcome for outcome in outcomes if outcome.failed]
    lines = [f"{shown(o.path, root)}: {o.first_error}" for o in failing]
    lines.append(f"{len(failing)} of {len(outcomes)} files fail alone")
    return lines


def shown(path: Path, root: Path) -> str:
    """The path relative to ``root`` when it lies under it, else as given."""
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def parse(argv: list[str] | None) -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--files", nargs="+", type=Path, help="run only these files")
    parser.add_argument("--root", type=Path, default=ROOT, help="where pytest runs")
    parser.add_argument("--jobs", type=int, default=1, help="files run at a time")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run the files alone, print the failures, and exit 1 when any fails."""
    args = parse(argv)
    paths = args.files or find_test_files(args.root)
    outcomes = run_all(paths, args.root, args.jobs)
    sys.stdout.write("".join(f"{line}\n" for line in report(outcomes, args.root)))
    return 1 if any(outcome.failed for outcome in outcomes) else 0


if __name__ == "__main__":
    raise SystemExit(main())
