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


@dataclasses.dataclass(frozen=True)
class Outcome:
    """One test file's run on its own: whether it passed, how long, the first failure.

    ``report`` keeps what pytest printed for a failing file, so the log says why
    it failed and not only which test did (issue #5401).
    """

    name: str
    passed: bool
    seconds: float
    first_failure: str = ""
    report: str = ""

    def line(self) -> str:
        """The one line printed for this file."""
        verdict = "passed" if self.passed else f"FAILED ({self.first_failure})"
        return f"{self.name}: {verdict} in {self.seconds:.1f} s"

    def printed(self) -> str:
        """The verdict line, followed by pytest's own report when the file failed."""
        if self.passed or not self.report:
            return self.line()
        return f"{self.line()}\n{self.report}"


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
    first = found.group(1) if found else f"pytest exited {done.returncode}"
    # Exit code 5 means the file holds no tests, which is not a dependence.
    if done.returncode in (0, 5):
        return Outcome(name, passed=True, seconds=seconds)
    report = "\n".join(part.rstrip() for part in (done.stdout, done.stderr) if part.strip())
    return Outcome(name, passed=False, seconds=seconds, first_failure=first, report=report)


#: Why the gate passes over the commit of the layer-folder move once (ADR-DEV-047).
BEFORE_THE_MOVE = (
    "the merge base predates the layer-folder move (ADR-DEV-047), which changes every"
    " test file's imports; running each of them alone would outlast CI's job, so this skips once"
)


def before_the_folder_move(base: str, cwd: pathlib.Path | None = None) -> bool:
    """Whether the merge base with ``base`` still has the old flat layout: no ``src/dev_org/foundation/``."""
    merge_base = _git(["merge-base", base, "HEAD"], cwd)
    found = subprocess.run(
        ["git", "cat-file", "-e", f"{merge_base}:src/dev_org/foundation"],
        cwd=cwd,
        capture_output=True,
        check=False,
    )
    return found.returncode != 0


def main(argv: list[str]) -> int:
    """Run every changed test file alone; exit 1 when any of them fails."""
    base = argv[0] if argv else "origin/main"
    if subprocess.run(
        ["git", "rev-parse", "-q", "--verify", base], capture_output=True, check=False
    ).returncode:
        sys.stdout.write(f"run_tests_alone: {base} is not fetched; skipped" + "\n")
        return 0
    if before_the_folder_move(base):
        sys.stdout.write(f"run_tests_alone: {BEFORE_THE_MOVE}" + "\n")
        return 0
    outcomes = [run_alone(name) for name in changed_test_files(base)]
    for outcome in outcomes:
        sys.stdout.write(outcome.printed() + "\n")
    return 1 if any(not outcome.passed for outcome in outcomes) else 0


def _git(args: list[str], cwd: pathlib.Path | None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
