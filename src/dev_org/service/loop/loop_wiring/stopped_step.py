"""The idle groomer's reader and writer for issues that stopped (issue #4109).

The core's :mod:`dev_org.core.plan.groom.stopped_groom` chooses what happens to a
``stopped`` issue; this adapter gathers the facts it chooses from and carries
the choice out on the board (ADR-DEV-012). The facts come from the issue's
comments (the stop's diagnosis, the last report, the kept tag or pushed
branch) and from ``origin/main`` (whether each test the criteria name is there).
"""

from __future__ import annotations

import contextlib
import re
import subprocess
from typing import TYPE_CHECKING, Protocol

from dev_org.core.observe.flow.flow.same_test_hold import FAILS_KIND, MOVING_KIND
from dev_org.core.plan.groom.stopped_groom import HOLD_MARKER, TOO_BIG, StoppedChoice, StoppedIssue
from dev_org.foundation.support.git_run import run_git
from dev_org.model.backlog.set_aside import aside_of, had_last_round, waits_for
from dev_org.model.results import attempt_count
from dev_org.model.slices.released_split import named_tests, saved_tag

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_org.model.board.board import BoardIssue

#: The diagnoses a stop's comments may name, newest first wins.
KINDS = TOO_BIG | {
    "engine-stops-early",
    FAILS_KIND,
    # A failing number that moved is a timing test, never a split (issue #5286).
    MOVING_KIND,
    "step-fails",
    "evidence-refused",
    "proposal-fails",
    "split-keeps-failing",
}
#: The diagnosis when no comment names one.
UNKNOWN = "attempts-failed"

_KIND = re.compile(r"`([a-z]+(?:-[a-z]+)+)`")
_BRANCH = re.compile(r"Its branch `([^`]+)` is pushed")
_NOTE_OPENING = "**Needs you"
_OWN_MARKER = "<!-- dev-org:"


class StoppedBoard(Protocol):
    """The board operations the stopped groom reads and writes."""

    def issue_comments(self, external_id: str) -> Sequence[str]:
        """The issue's comment bodies, oldest first."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on the issue."""
        ...

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label."""
        ...

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take one label off."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Change the issue's state or body."""
        ...


def diagnosis(comments: Sequence[str]) -> str:
    """The newest diagnosis a comment names, or :data:`UNKNOWN`."""
    for comment in reversed(comments):
        named = [str(kind) for kind in _KIND.findall(comment) if kind in KINDS]
        if named:
            return named[0]
    return UNKNOWN


def last_report(comments: Sequence[str]) -> str:
    """The newest comment that is not dev-org's own note."""
    return next((c for c in reversed(comments) if not _own(c)), "")


def _own(comment: str) -> bool:
    """Whether the comment is dev-org's own: the stopped note, or a groomer's round or set-aside."""
    return comment.lstrip().startswith(_NOTE_OPENING) or _OWN_MARKER in comment


def held(comments: Sequence[str]) -> bool:
    """Whether a comment after the newest stopped note carries the hold marker (issue #6156)."""
    stops = [index for index, comment in enumerate(comments) if comment.lstrip().startswith(_NOTE_OPENING)]
    since = stops[-1] + 1 if stops else 0
    return any(HOLD_MARKER in comment for comment in comments[since:])


def kept_work(comments: Sequence[str]) -> str:
    """The newest kept ``partial/`` tag, else the pushed branch the stopped note names."""
    tag = saved_tag(comments)
    if tag:
        return tag
    branches = [match.group(1) for comment in comments for match in _BRANCH.finditer(comment)]
    return branches[-1] if branches else ""


class BoardStopped:
    """Read a stopped issue's facts and write the groomer's choice, in the checkout ``root``."""

    def __init__(self, board: Callable[[], StoppedBoard], root: Path, strongest: str = "") -> None:
        """Bind the adapter to the board, opened lazily, the checkout, and the strongest engine's label."""
        self.board = board
        self.root = root
        self.strongest = strongest

    def on_main(self, test: str) -> bool:
        """Whether a ``path::name`` test is on ``origin/main``."""
        path, _, name = test.partition("::")
        found = run_git(self.root, ["grep", "-q", "-w", f"def {name}", "origin/main", "--", path])
        return found[0] == 0

    def evidence(self, issue: BoardIssue) -> tuple[str, ...]:
        """For each test the criteria name, itself when it is on main, else ""; () when one is unnamed."""
        tests = named_tests(issue.body)
        if not tests or any("::" not in test for test in tests):
            return ()
        run_git(self.root, ["fetch", "origin", "main"])
        return tuple(f"`{test}` is on main" if self.on_main(test) else "" for test in tests)

    def read_stopped(self, issue: BoardIssue) -> StoppedIssue:
        """The facts the stop left on the issue."""
        comments = list(self.board().issue_comments(issue.external_id))
        return StoppedIssue(
            issue=issue,
            diagnosis=diagnosis(comments),
            last_report=last_report(comments),
            kept_work=kept_work(comments),
            evidence_on_main=self.evidence(issue),
            last_round_done=had_last_round(comments),
            aside=aside_of(comments),
            waits_for=waits_for(comments),
            strongest_label=self.strongest,
            held=held(comments),
        )

    def write_stopped(self, issue: BoardIssue, choice: StoppedChoice) -> None:
        """Carry the choice out: comment, body, labels, and the close when it is done."""
        board = self.board()
        number = issue.external_id
        board.add_issue_comment(number, choice.comment)
        if choice.body:
            board.update_issue(number, {"body": choice.body})
        for label in choice.add_labels:
            board.add_issue_label(number, label)
        for label in choice.remove_labels:
            board.remove_issue_label(number, label)
        if choice.action == "close":
            board.update_issue(number, {"state": "closed"})
        if choice.attempts_allowed:
            self.allow(number, choice.attempts_allowed)

    def allow(self, number: str, allowed: int) -> None:
        """Set the attempt ledger so the issue stops again after ``allowed`` failures (issue #4496)."""
        folder = attempt_count.ledger_dir(lambda *args: run_git(self.root, args)[1])
        attempt_count.allow_attempts(folder, f"GH-{number.rsplit('-', 1)[-1]}", allowed)


def attempt_forgiver(root: Path) -> Callable[[str], None]:
    """The loop's step that gives an issue back an attempt spent on broken checks (issue #4791)."""

    def forgive(issue: str) -> None:
        # A git that cannot answer leaves the count as it is; it never stops the loop.
        with contextlib.suppress(RuntimeError, OSError, subprocess.TimeoutExpired):
            folder = attempt_count.ledger_dir(lambda *args: run_git(root, args)[1])
            attempt_count.forgive_one(folder, f"GH-{issue.rsplit('-', 1)[-1]}")

    return forgive


__all__ = [
    "KINDS",
    "UNKNOWN",
    "BoardStopped",
    "StoppedBoard",
    "attempt_forgiver",
    "diagnosis",
    "held",
    "kept_work",
    "last_report",
]
