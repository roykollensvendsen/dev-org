"""A rebase that stops on a test commit main superseded is retried (issue #1283)."""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.core.merge.gate import merge_pass
from dev_org.core.merge.gate.merge_pass import Checkout, update_skipping_superseded

if TYPE_CHECKING:
    from pathlib import Path

_ENV = {
    "GIT_EDITOR": "true",
    "PATH": "/usr/bin:/bin",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.org",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.org",
}

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _runner(folder: Path):
    def git(*args: str) -> tuple[int, str]:
        done = subprocess.run(
            ["git", "-C", str(folder), *args],
            capture_output=True,
            text=True,
            check=False,
            env=_ENV | {"HOME": str(folder)},
        )
        return done.returncode, done.stdout

    return git


def _commit(git, folder: Path, path: str, text: str, message: str) -> str:
    target = folder / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    git("add", path)
    git("commit", "-q", "-m", message)
    return git("rev-parse", "HEAD")[1].strip()


def _scratch(tmp_path: Path, conflicted: str):
    """A repo where the PR branch and main both change ``conflicted``."""
    git = _runner(tmp_path)
    git("init", "-q", "-b", "main")
    _commit(git, tmp_path, conflicted, "one\n", "base")
    git("checkout", "-q", "-b", "pr")
    _commit(git, tmp_path, "src/feature.py", "x = 1\n", "the PR's work")
    _commit(git, tmp_path, "tests/test_feature.py", "def test_x():\n    pass\n", "the PR's own test")
    pr_commit = _commit(git, tmp_path, conflicted, "weak\n", "a weaker change")
    git("checkout", "-q", "main")
    main_commit = _commit(git, tmp_path, conflicted, "strong\n", "main's stronger change")
    git("checkout", "-q", "pr")
    return git, pr_commit, main_commit


def test_a_superseded_test_commit_is_skipped_tested_and_pushed(tmp_path: Path) -> None:
    git, pr_commit, main_commit = _scratch(tmp_path, "tests/test_timing.py")
    events: list[tuple[str, dict[str, object]]] = []
    comments: list[str] = []
    tested: list[list[str]] = []
    pushed: list[bool] = []

    def run_tests(named: list[str]) -> bool:
        tested.append(named)
        return True

    checkout = Checkout(
        git=git, run_tests=run_tests, push=lambda: pushed.append(True) or True, comment=comments.append
    )
    assert update_skipping_superseded("1266", checkout, "main", lambda e, p: events.append((e, p)))

    assert pushed == [True]
    assert tested == [["tests/test_feature.py"]]
    assert events == [
        ("merge.commit_skipped", {"pr": "1266", "commit": pr_commit, "superseded_by": main_commit})
    ]
    assert pr_commit in comments[0]
    assert main_commit in comments[0]
    assert (tmp_path / "tests/test_timing.py").read_text(encoding="utf-8") == "strong\n"
    assert (tmp_path / "src/feature.py").exists()


def test_the_branch_is_not_pushed_when_its_tests_fail(tmp_path: Path) -> None:
    git, _, _ = _scratch(tmp_path, "tests/test_timing.py")
    pushed: list[bool] = []
    events: list[str] = []
    checkout = Checkout(git=git, run_tests=lambda _named: False, push=lambda: pushed.append(True) or True)
    assert not update_skipping_superseded("1266", checkout, "main", lambda e, _p: events.append(e))
    assert pushed == []
    assert events == []


def test_a_conflict_in_source_code_is_left_alone(tmp_path: Path) -> None:
    git, _, _ = _scratch(tmp_path, "src/timing.py")
    before = git("rev-parse", "HEAD")[1]
    pushed: list[bool] = []
    comments: list[str] = []
    checkout = Checkout(
        git=git, run_tests=lambda _n: True, push=lambda: pushed.append(True) or True, comment=comments.append
    )
    assert not update_skipping_superseded("1266", checkout, "main")
    assert pushed == []
    assert comments == []
    assert git("rev-parse", "HEAD")[1] == before
    assert git("status", "--porcelain")[1] == ""


def test_a_gateway_without_a_checkout_keeps_todays_refusal() -> None:
    assert merge_pass.retry_superseded(object(), "1266", None) is False


def test_a_gateway_checkout_runs_the_retry() -> None:
    class Gateway:
        def update_in_checkout(self, *, pr, work, record):
            del record
            return pr == "1266" and work is update_skipping_superseded

    assert merge_pass.retry_superseded(Gateway(), "1266", None) is True
