"""The self-review round wired to a delivery's git and its local tests (issue #4282).

``self_review`` decides; this file gives it the working copy: which files the
engine changed, the touching tests to run again, a commit and push to keep a
fix, and a checkout to drop one.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from typing import TYPE_CHECKING, cast

from dev_org.core.delivery.steps.delivery.check_env import checks_environment
from dev_org.core.delivery.steps.delivery.checks import run_check
from dev_org.core.delivery.steps.delivery.local_tests import local_tests
from dev_org.core.delivery.steps.delivery.self_review import (
    FixHooks,
    Round,
    SelfReviewInput,
    expected_files,
    facts_of,
    run_self_review,
)
from dev_org.core.delivery.workspace.processes import check_mark
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

    from dev_org.core.delivery.steps.delivery.pr_review import ReviewEngine


#: The seconds the tests a fix touches may take before the fix is dropped.
TEST_LIMIT_S = 300.0


def sandboxed_tests(
    folder: pathlib.Path, limit: float = TEST_LIMIT_S, *, attempt_id: str = ""
) -> Callable[[list[str]], bool]:
    """Run tests in ``folder`` as the delivery's checks run: no credential, the attempt's own home.

    The tests carry the attempt's check mark, as the local checks do, so a test
    left running is found and ended with its attempt (issue #5460).
    """

    def tests_pass(tests: list[str]) -> bool:
        env = checks_environment(
            {**os.environ, **forms.check_sandbox(folder), **check_mark(attempt_id)},
            sandbox=folder / forms.SANDBOX_DIRNAME,
        )
        command = shlex.join(["uv", "run", "pytest", "-q", "-x", *tests])
        try:
            done = run_check(command, cwd=folder, env=env, timeout=limit)
        except OSError, subprocess.TimeoutExpired:  # a fix that cannot prove itself in time is dropped
            return False
        return done.returncode == 0

    return tests_pass


def git_hooks(
    git: Callable[..., str],
    folder: pathlib.Path,
    branch: str,
    tests_pass: Callable[[list[str]], bool],
) -> FixHooks:
    """Hooks that read and change the working copy through ``git``."""

    def changed() -> list[str]:
        return [line[3:].strip() for line in git("status", "--porcelain").splitlines() if line[3:].strip()]

    def run_tests(files: list[str]) -> bool:
        tests = local_tests(files, folder)
        if not tests:  # a fix that needs the whole suite is too large for this round
            return False
        return tests_pass(list(tests))

    def keep(files: list[str], message: str) -> None:
        git("add", "--", *files)
        git("commit", "-m", message)
        git("push", "origin", f"HEAD:refs/heads/{branch}")

    def drop(files: list[str]) -> None:
        git("checkout", "HEAD", "--", *files)

    return FixHooks(changed=changed, run_tests=run_tests, keep=keep, drop=drop)


def self_review(
    engine: object,
    git: Callable[..., str],
    folder: pathlib.Path,
    emit: Callable[[dict[str, object]], None],
    given: dict[str, str],
) -> Round:
    """Run one round for the opening delivery; ``given`` holds its ``diff``, ``issue`` and ``branch``."""
    keys: tuple[str, ...] = ("task_id", "attempt_id", "external_id")
    where = {key: given[key] for key in keys if key in given}
    expected = expected_files(given["issue"])
    round_input = SelfReviewInput(given["diff"], facts_of(given["diff"]), expected, str(folder))
    tests = sandboxed_tests(folder, attempt_id=given.get("attempt_id", ""))
    hooks = git_hooks(git, folder, given["branch"], tests)
    return run_self_review(cast("ReviewEngine", engine), round_input, hooks, emit=emit, where=where)
