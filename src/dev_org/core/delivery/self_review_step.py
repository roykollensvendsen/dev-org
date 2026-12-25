"""The self-review round wired to a delivery's git and its local tests (issue #4282).

``self_review`` decides; this file gives it the working copy: which files the
engine changed, the touching tests to run again, a commit and push to keep a
fix, and a checkout to drop one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from dev_org.core.delivery.local_tests import local_tests
from dev_org.core.delivery.self_review import (
    FixHooks,
    Round,
    SelfReviewInput,
    expected_files,
    facts_of,
    run_self_review,
)

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

    from dev_org.core.delivery.pr_review import ReviewEngine


def no_test_runner(tests: list[str]) -> bool:
    """Until a test runner is wired in, no fix can prove itself, so every fix is dropped."""
    del tests
    return False


def git_hooks(
    git: Callable[..., str],
    folder: pathlib.Path,
    branch: str,
    tests_pass: Callable[[list[str]], bool] = no_test_runner,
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
    hooks = git_hooks(git, folder, given["branch"])
    return run_self_review(cast("ReviewEngine", engine), round_input, hooks, emit=emit, where=where)
