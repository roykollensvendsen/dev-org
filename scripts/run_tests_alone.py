#!/usr/bin/env python3
"""Run each test file a branch changed on its own, in a fresh pytest process.

A shuffled whole-suite run only shuffles inside one process, so a test file
that passes only because another file left state behind can slip through for
many runs (DEL-R66, GEN-R50, issue #5091). Running each changed test file
alone catches that dependence on the branch that brings it in.

Usage: ``python scripts/run_tests_alone.py [BASE]``; BASE defaults to
``origin/main``. Without that ref the script says so and passes.
"""

from __future__ import annotations

import dataclasses
import pathlib
import re
import subprocess
import sys
import time

_FAILED = re.compile(r"^(?:FAILED|ERROR) (\S+)", re.MULTILINE)
_REPORT_START = re.compile(r"^=+ (?:FAILURES|ERRORS) =+$", re.MULTILINE)

#: The most lines of pytest's failure report kept for one file, so a long
#: traceback cannot drown the CI log.
_REPORT_LINES = 120


@dataclasses.dataclass(frozen=True)
class Outcome:
    """One test file's run on its own: whether it passed, how long, the first failure."""

    name: str
    passed: bool
    seconds: float
    first_failure: str = ""
    failure_report: str = ""

    def line(self) -> str:
        """The one line printed for this file."""
        verdict = "passed" if self.passed else f"FAILED ({self.first_failure})"
        return f"{self.name}: {verdict} in {self.seconds:.1f} s"

    def report(self) -> str:
        """The verdict line, followed by why the file failed when it did (issue #5401)."""
        if not self.failure_report:
            return self.line()
        indented = "\n".join(f"    {text}" for text in self.failure_report.splitlines())
        return f"{self.line()}\n{indented}"


def _failure_report(stdout: str) -> str:
    """The failure report pytest printed, from its FAILURES or ERRORS section on."""
    start = _REPORT_START.search(stdout)
    if start is None:
        return stdout.strip()
    lines = stdout[start.start() :].rstrip().splitlines()
    if len(lines) > _REPORT_LINES:
        lines = [*lines[:_REPORT_LINES], f"... {len(lines) - _REPORT_LINES} more lines left out"]
    return "\n".join(lines)


def changed_test_files(base: str, cwd: pathlib.Path | None = None) -> list[str]:
    """The test files changed since the merge base with ``base``, deleted ones left out."""
    merge_base = _git(["merge-base", base, "HEAD"], cwd)
    names = _git(["diff", "--name-only", "--diff-filter=d", merge_base, "--", "tests"], cwd)
    return [
        name
        for name in names.split()
        if pathlib.PurePath(name).name.startswith("test_") and name.endswith(".py")
    ]


def run_alone(name: str, cwd: pathlib.Path | None = None) -> Outcome:
    """Run one test file in its own pytest process and report the outcome."""
    started = time.monotonic()
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-rfE", "-p", "no:cacheprovider", name],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    seconds = time.monotonic() - started
    found = _FAILED.search(done.stdout)
    # Exit code 5 means the file holds no tests, which is not a dependence.
    if done.returncode in (0, 5):
        return Outcome(name, passed=True, seconds=seconds)
    first = found.group(1) if found else f"pytest exited {done.returncode}"
    return Outcome(
        name,
        passed=False,
        seconds=seconds,
        first_failure=first,
        failure_report=_failure_report(done.stdout + done.stderr),
    )


def main(argv: list[str]) -> int:
    """Run every changed test file alone; exit 1 when any of them fails."""
    base = argv[0] if argv else "origin/main"
    if subprocess.run(
        ["git", "rev-parse", "-q", "--verify", base], capture_output=True, check=False
    ).returncode:
        sys.stdout.write(f"run_tests_alone: {base} is not fetched; skipped" + "\n")
        return 0
    outcomes = [run_alone(name) for name in changed_test_files(base)]
    for outcome in outcomes:
        sys.stdout.write(outcome.report() + "\n")
    return 1 if any(not outcome.passed for outcome in outcomes) else 0


def _git(args: list[str], cwd: pathlib.Path | None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
