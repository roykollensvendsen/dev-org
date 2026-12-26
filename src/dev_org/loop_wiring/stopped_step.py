"""The idle groomer's reader and writer for issues that stopped (issue #4109).

The core's :mod:`dev_org.core.stopped_groom` chooses what happens to a
``stopped`` issue; this adapter gathers the facts it chooses from and carries
the choice out on the board (ADR-DEV-012). The facts come from the issue's
comments (the stop's diagnosis, the last report, the kept tag or pushed
branch) and from ``origin/main`` (whether each test the criteria name is there).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Protocol

from dev_org.core.released_split import named_tests, saved_tag
from dev_org.core.stopped_groom import TOO_BIG, SetAside, StoppedChoice, StoppedIssue, set_aside_of
from dev_org.git_run import run_git

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_org.core.board import BoardIssue

#: The diagnoses a stop's comments may name, newest first wins.
KINDS = TOO_BIG | {"engine-stops-early", "same-test-fails", "step-fails", "evidence-refused"}
#: The diagnosis when no comment names one.
UNKNOWN = "attempts-failed"

_KIND = re.compile(r"`([a-z]+(?:-[a-z]+)+)`")
_BRANCH = re.compile(r"Its branch `([^`]+)` is pushed")
_NOTE_OPENING = "**Needs you"
_LESSON = re.compile(r"lesson issue #(\d+)")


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
    """The newest comment that is not dev-org's own stopped note."""
    return next((c for c in reversed(comments) if not c.lstrip().startswith(_NOTE_OPENING)), "")


def kept_work(comments: Sequence[str]) -> str:
    """The newest kept ``partial/`` tag, else the pushed branch the stopped note names."""
    tag = saved_tag(comments)
    if tag:
        return tag
    branches = [match.group(1) for comment in comments for match in _BRANCH.finditer(comment)]
    return branches[-1] if branches else ""


def waits_for(comments: Sequence[str]) -> str:
    """The newest lesson issue a comment says the stop waits for, or ""."""
    found = [match.group(1) for comment in comments for match in _LESSON.finditer(comment)]
    return found[-1] if found else ""


class BoardStopped:
    """Read a stopped issue's facts and write the groomer's choice, in the checkout ``root``."""

    def __init__(self, board: Callable[[], StoppedBoard], root: Path) -> None:
        """Bind the adapter to the board, opened lazily, and the main checkout."""
        self.board = board
        self.root = root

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
            waits_for=waits_for(comments),
            set_aside=self.set_aside(comments),
        )

    def is_closed(self, number: str) -> bool:
        """Whether issue ``number`` is closed; False when the board cannot say."""
        read = getattr(self.board(), "read_issue", None)
        return read is not None and read(number).get("state") == "closed"

    def set_aside(self, comments: Sequence[str]) -> SetAside | None:
        """The set-aside the comments leave the issue under, with whether its awaited issue closed."""
        found = set_aside_of(comments)
        if found is None:
            return None
        base, waits = found
        return SetAside(base=base, waits_for=waits, waits_for_closed=bool(waits) and self.is_closed(waits))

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


__all__ = [
    "KINDS",
    "UNKNOWN",
    "BoardStopped",
    "StoppedBoard",
    "diagnosis",
    "kept_work",
    "last_report",
    "waits_for",
]
