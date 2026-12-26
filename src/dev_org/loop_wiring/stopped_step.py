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
from dev_org.core.stopped_groom import (
    STRONGEST,
    TOO_BIG,
    SetAside,
    StoppedChoice,
    StoppedIssue,
    set_aside_of,
)
from dev_org.git_run import run_git

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_org.core.board import BoardIssue

#: The diagnoses a stop's comments may name, newest first wins.
KINDS = TOO_BIG | {
    "engine-stops-early",
    "same-test-fails",
    "step-fails",
    "evidence-refused",
    "split-keeps-failing",
    "groom-keeps-failing",
}
#: The diagnosis when no comment names one.
UNKNOWN = "attempts-failed"

_KIND = re.compile(r"`([a-z]+(?:-[a-z]+)+)`")
_BRANCH = re.compile(r"Its branch `([^`]+)` is pushed")
_NOTE_OPENING = "**Needs you"
#: The hidden line on each of the groomer's own comments, so none is read as an engine's report.
GROOMED_MARK = "<!-- dev-org:stopped-groom -->"
#: What a comment says when a split of the issue was already tried.
_SPLIT_TRIED = (
    "The groomer proposes a split",
    "a split proposal for this issue",
    "The split proposal for this issue failed",
)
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
    """The newest comment that is neither dev-org's stopped note nor the groomer's own."""
    return next((c for c in reversed(comments) if not _own_note(c)), "")


def _own_note(comment: str) -> bool:
    """Whether dev-org wrote the comment about the stop itself."""
    return GROOMED_MARK in comment or comment.lstrip().startswith(_NOTE_OPENING)


def split_tried(comments: Sequence[str]) -> bool:
    """Whether a comment says a split of the issue was already tried."""
    return any(words in comment for comment in comments for words in _SPLIT_TRIED)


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

    def __init__(self, board: Callable[[], StoppedBoard], root: Path, strongest_label: str = "") -> None:
        """Bind the adapter to the board, opened lazily, and the main checkout.

        ``strongest_label`` is the label that pins an issue to the strongest
        engine; empty when no engine is stronger than the configured one.
        """
        self.board = board
        self.root = root
        self.strongest_label = strongest_label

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
            split_tried=split_tried(comments),
            waits_for=self.open_wait(comments),
            set_aside=self.set_aside(comments),
        )

    def open_wait(self, comments: Sequence[str]) -> str:
        """The issue the stop waits for while it is open; a closed one would bring the issue back at once."""
        number = waits_for(comments)
        return "" if number and self.is_closed(number) else number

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
        board.add_issue_comment(number, f"{choice.comment}\n\n{GROOMED_MARK}")
        if choice.body:
            board.update_issue(number, {"body": choice.body})
        if choice.engine == STRONGEST and self.strongest_label:  # pinned before it is ready to pick
            board.add_issue_label(number, self.strongest_label)
        for label in choice.add_labels:
            board.add_issue_label(number, label)
        for label in choice.remove_labels:
            board.remove_issue_label(number, label)
        if choice.action == "close":
            board.update_issue(number, {"state": "closed"})


__all__ = [
    "GROOMED_MARK",
    "KINDS",
    "UNKNOWN",
    "BoardStopped",
    "StoppedBoard",
    "diagnosis",
    "kept_work",
    "last_report",
    "split_tried",
    "waits_for",
]
