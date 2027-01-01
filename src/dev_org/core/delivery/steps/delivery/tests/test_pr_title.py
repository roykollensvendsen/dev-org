"""A pull request's title is its oldest ``feat`` or ``fix`` subject (GIT-R11, issue #5991).

The title is the subject of the oldest ``feat`` or ``fix`` commit on the
branch, or else of the oldest commit, worked out again at every push. These
tests build real branches with real git, so a change to the order in which
the commits are listed would give the wrong title here first.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.delivery.steps.delivery.pr_body import PrBodyMixin

if TYPE_CHECKING:
    import pathlib

BRANCH = "task/5991-title"
ISSUE_TITLE = "A test proves a PR's title is its oldest feat or fix subject"
TRAILERS = "Issue: #5991\nEngine: claude\nModel: opus\nSession: s-5991"


class _Titler(PrBodyMixin):
    """The title rule alone, reading a real repository with git."""

    def __init__(self, repo: pathlib.Path) -> None:
        """Read the branches of ``repo``."""
        self.repo = repo

    def _git(self, *args: str) -> str:
        done = subprocess.run(
            ["git", *args],
            cwd=self.repo,
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode != 0:
            raise DeliveryError(done.stderr.strip())
        return done.stdout

    def title(self, branch: str) -> str:
        """The title the runner gives the pull request of ``branch``."""
        return self._pr_title(branch, fallback=ISSUE_TITLE)


def _run(repo: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _commit(repo: pathlib.Path, subject: str) -> None:
    """Commit one new file with ``subject`` and the engine's trailers in its body."""
    name = f"f{len(list(repo.iterdir()))}.txt"
    (repo / name).write_text(subject, encoding="utf-8")
    _run(repo, "add", name)
    _run(repo, "commit", "-q", "-m", f"{subject}\n\nWhy it was made.\n\n{TRAILERS}")


@pytest.fixture
def repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """A repository with one commit on ``main`` and the delivery's branch checked out."""
    _run(tmp_path, "init", "-q", "-b", "main")
    _run(tmp_path, "config", "user.email", "dev-org@example.invalid")
    _run(tmp_path, "config", "user.name", "dev-org")
    _run(tmp_path, "config", "commit.gpgsign", "false")
    _commit(tmp_path, "chore: Start the project")
    _run(tmp_path, "checkout", "-q", "-b", BRANCH)
    return tmp_path


def _title(repo: pathlib.Path, branch: str = BRANCH) -> str:
    return _Titler(repo).title(branch)


def test_title_is_the_oldest_fix_or_feat_subject(repo: pathlib.Path) -> None:
    """A docs, then a fix, then a feat commit: the fix is the oldest change, so it names the PR."""
    _commit(repo, "docs: Explain how a cart is totalled")
    _commit(repo, "fix: Count a cart's discount only once")
    _commit(repo, "feat: Show the cart's total before checkout")
    assert _title(repo) == "fix: Count a cart's discount only once"


def test_title_without_a_change_commit_is_the_oldest_subject(repo: pathlib.Path) -> None:
    """Only test and docs commits: the oldest commit's subject names the PR."""
    _commit(repo, "test: Prove a cart's total with two items")
    _commit(repo, "docs: Explain how a cart is totalled")
    assert _title(repo) == "test: Prove a cart's total with two items"


def test_a_later_attempt_with_a_newer_feat_keeps_the_title(repo: pathlib.Path) -> None:
    """The second attempt's newer feat commit never takes the title from the first attempt's fix."""
    _commit(repo, "fix: Count a cart's discount only once")
    first = _title(repo)
    _commit(repo, "feat: Show the cart's total before checkout")
    assert _title(repo) == first == "fix: Count a cart's discount only once"


def test_unreadable_subjects_take_the_issue_title(repo: pathlib.Path) -> None:
    """A branch git cannot read, and a branch with no commits of its own, both take the issue's title."""
    assert _title(repo, "task/no-such-branch") == ISSUE_TITLE
    assert _title(repo) == ISSUE_TITLE


@pytest.mark.parametrize("ending", ["complete", "partial", "stopped"])
def test_title_has_no_maker_mark_and_no_partial_note(repo: pathlib.Path, ending: str) -> None:
    """Whichever way the attempt ended, the title is the bare subject, never the trailers or a note."""
    subject = "feat: Show the cart's total before checkout"
    _commit(repo, subject)
    if ending != "complete":
        _commit(repo, f"chore: Keep the {ending} attempt's work")
    title = _title(repo)
    assert title == subject
    for mark in ("(partial)", "partial", "Made by", "claude", "opus", "Engine:", "Session:", "#5991"):
        assert mark not in title
