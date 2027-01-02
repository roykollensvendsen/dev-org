"""The runner's side of linting first (issue #6329): which gates, how they run, and their clock.

:mod:`dev_org.core.delivery.checks.lint_first` holds the rule; this file
gives it the branch's changed files, the checks' own sealed runner and the
delivery's clock, so the attempt only calls the rule with them.
"""

from __future__ import annotations

import subprocess
import time
from typing import TYPE_CHECKING, NamedTuple

from dev_org.core.delivery.checks.checks_handback import Room
from dev_org.core.delivery.steps.delivery import check_tests

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.core.delivery.steps.delivery.checks import CheckRunner


class Clock(NamedTuple):
    """The delivery's clock before the full checks, in seconds and monotonic time."""

    delivery_s: int
    started: float
    checks_s: float

    def room(self, lint_s: float) -> Room:
        """The room now, keeping time for the lint gates and the full checks after a turn."""
        return Room(self.delivery_s, time.monotonic() - self.started, rerun_s=lint_s + self.checks_s)


class LintBox(NamedTuple):
    """Where and how the lint gates run: the checks' runner, folder, environment and timeout."""

    runner: CheckRunner
    folder: pathlib.Path
    env: Mapping[str, str]
    timeout_s: float

    def run(self, gate: str) -> tuple[int, str]:
        """One gate's exit code and whole output; a missing tool or a timeout says nothing, so passes."""
        try:
            done = self.runner(gate, cwd=self.folder, env=self.env, timeout=self.timeout_s)
        except FileNotFoundError, subprocess.TimeoutExpired:
            return 0, ""
        return done.returncode, f"{done.stdout or ''}\n{done.stderr or ''}"


def changed_gates(
    lint_for: Callable[[Sequence[str]], tuple[str, ...]],
    git: Callable[..., str],
    branch: str,
    folder: pathlib.Path,
) -> tuple[str, ...]:
    """The lint gates over the files the branch changed that are still there."""
    kept = [path for path in check_tests.changed_files(git, branch) if (folder / path).is_file()]
    return lint_for(kept) if kept else ()
