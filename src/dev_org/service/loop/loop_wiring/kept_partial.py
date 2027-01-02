"""A kept partial tried on main in a scratch worktree, and opened as a PR (issue #3927).

The same folder's :class:`SameFailureHold` reads the failing-test notes a
closed partial left on its issue (issue #6848): the next attempt's brief
names those tests, and an issue whose last two attempts failed on the same
tests waits for a diagnosis until someone comments on it or edits it.

The core's :func:`~dev_org.model.slices.released_split.open_if_whole` decides; this
adapter does the git, test and GitHub work it names (ADR-DEV-012). The
scratch worktree is created from ``origin/main``, the tag is merged into it,
and it is removed again whatever the result.
"""

from __future__ import annotations

import dataclasses
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from dev_org.core.delivery.attempts.retry_gate import WAITS_FOR_DIAGNOSIS
from dev_org.core.generation.build.runner import run_program
from dev_org.foundation.support.git_run import run_git
from dev_org.model.results.released_failures import brief_note, waits_for_diagnosis
from dev_org.model.slices.released_split import saved_tag

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.model.board.board import BoardIssue

    Select = Callable[..., BoardIssue | None]

#: How long the named tests may run before the attempt counts as failed.
TEST_TIMEOUT = 900


class CommentReader(Protocol):
    """The one board operation the adapter reads: an issue's comments."""

    def issue_comments(self, external_id: str) -> Sequence[str]:
        """The issue's comment bodies, oldest first."""
        ...


def branch_for(tag: str) -> str:
    """The branch a kept partial's pull request is opened from."""
    return "kept/" + tag.removeprefix("partial/").replace("/", "-")


def pull_request_body(issue: BoardIssue, tag: str) -> str:
    """The body of the pull request that opens a kept partial and closes its issue."""
    number = issue.external_id.removeprefix("GH-")
    return (
        f"## Intent\n\nThe work kept under the tag `{tag}` passes the tests the issue's "
        "criteria name once applied onto main, so it opens as a pull request instead of "
        f"waiting for a split.\n\nCloses #{number}\n"
    )


class GitKeptPartial:
    """Try a kept partial on main and open it as a pull request, in the main checkout ``root``."""

    def __init__(self, board: Callable[[], CommentReader], root: Path) -> None:
        """Bind the adapter to the board it reads tags from, opened lazily, and the checkout."""
        self.board = board
        self.root = root
        self._ready: dict[str, Path] = {}

    def saved_tag(self, external_id: str) -> str:
        """The newest saved-work tag named in the issue's comments."""
        return saved_tag(self.board().issue_comments(external_id))

    def tests_pass(self, tag: str, tests: Sequence[str]) -> bool:
        """Merge the tag onto main in a scratch worktree and run the named tests there."""
        scratch = Path(tempfile.mkdtemp(prefix="kept-partial-")) / "work"
        steps: list[Sequence[str]] = [
            ["fetch", "origin", "main", "tag", tag],
            ["worktree", "add", "--detach", str(scratch), "origin/main"],
        ]
        if any(run_git(self.root, step)[0] != 0 for step in steps):
            return False
        if run_git(scratch, ["merge", "--no-edit", tag])[0] == 0 and _tests_pass(scratch, tests):
            self._ready[tag] = scratch
            return True
        self._remove(scratch)
        return False

    def open_pull_request(self, issue: BoardIssue, tag: str) -> str:
        """Push the merged work and open a pull request that closes the issue; return its address."""
        scratch = self._ready.pop(tag)
        try:
            branch = branch_for(tag)
            if run_git(scratch, ["push", "origin", f"HEAD:refs/heads/{branch}"])[0] != 0:
                msg = f"git push of {branch} failed"
                raise RuntimeError(msg)
            words = ["--head", branch, "--title", issue.title, "--body", pull_request_body(issue, tag)]
            made = run_program(["gh", "pr", "create", *words], cwd=scratch)
            if not made.passed:
                raise RuntimeError(made.stderr.strip() or "the pull request was not opened")
            return made.stdout.strip()
        finally:
            self._remove(scratch)

    def _remove(self, scratch: Path) -> None:
        run_git(self.root, ["worktree", "remove", "--force", str(scratch)])


def _tests_pass(scratch: Path, tests: Sequence[str]) -> bool:
    """Whether the named tests pass in the scratch worktree, run with its own environment."""
    return run_program(
        ["uv", "run", "python", "-m", "pytest", "-q", *tests], cwd=scratch, timeout=TEST_TIMEOUT
    ).passed


class AuthoredComments(Protocol):
    """The one board read the hold needs: an issue's comments with their authors."""

    def issue_comments_authored(self, external_id: str) -> Sequence[Mapping[str, object]]:
        """Each comment of the issue with its author, oldest first."""
        ...


class SameFailureHold:
    """Hold back an issue whose last two closed attempts failed the same tests (issue #6848)."""

    def __init__(self, board: Callable[[], AuthoredComments]) -> None:
        """Bind the hold to the board it reads comments from, opened when a pick is made."""
        self.board = board

    def _comments(self, issue: BoardIssue) -> Sequence[Mapping[str, object]] | None:
        try:
            return self.board().issue_comments_authored(issue.external_id)
        except OSError, RuntimeError, ValueError:
            return None  # an unreadable board lets the pick through unchanged

    def judged(self, issue: BoardIssue) -> BoardIssue | None:
        """The issue with its last failing tests in its brief, or None when it waits."""
        comments = self._comments(issue)
        if not comments:
            return issue
        if waits_for_diagnosis(comments, issue.body):
            return None
        note = brief_note(comments)
        return dataclasses.replace(issue, body=note + issue.body) if note else issue

    def selecting(self, select: Select) -> Select:
        """The loop's selection, asked again without each picked issue that waits."""

        def _select(issues: list[BoardIssue], **kwargs: object) -> BoardIssue | None:
            left = list(issues)
            while (picked := select(left, **kwargs)) is not None:
                judged = self.judged(_original(left, picked))
                if judged is not None:
                    return judged
                _skip(kwargs.get("on_skip"), picked)
                left = [issue for issue in left if issue.external_id != picked.external_id]
            return None

        return _select


def _original(issues: Sequence[BoardIssue], picked: BoardIssue) -> BoardIssue:
    """The issue as the board gave it, before an inner step rewrote its brief."""
    return next((issue for issue in issues if issue.external_id == picked.external_id), picked)


def _skip(on_skip: object, issue: BoardIssue) -> None:
    if callable(on_skip):
        on_skip(issue, WAITS_FOR_DIAGNOSIS)
