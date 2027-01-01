"""The groomer closes a newer issue that repeats an older one (issue #4083).

On 25 December the board held several groups of open issues that said the
same thing under one epic, such as issue #3642, issue #3727, issue #3956 and
issue #4001. They name the same files, so the loop took one and refused the
rest, and the waiting count looked larger than the work.

Two titles say the same thing when, compared in lower case without stop words
and punctuation, they share at least 80% of the longer title's words (the rule
of issue #4082). Titles that repeat each other in a chain form one group. Of
each group under the same epic the oldest issue is kept and the newer ones are
closed as ``not planned`` with a comment naming the kept issue, so a person
can reopen one. An issue with an open pull request, a branch of a running
attempt, or a ``needs:human`` label is never closed.

The core decides which issues; closing one is the board the caller hands in
(ADR-DEV-012).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Sequence

    from dev_org.model.board.board import BoardIssue

    Emit = Callable[[str, dict[str, object]], None]

#: The share of words two titles must have in common to say the same thing.
SAME_SHARE = 0.8
#: The most repeats one groom round closes.
MAX_CLOSES = 3
HUMAN_LABEL = "needs:human"
#: Words that carry no meaning of their own in a title.
STOP_WORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "for", "from", "in", "into", "is", "it",
    "its", "of", "on", "only", "or", "so", "that", "the", "then", "this", "to", "was", "when", "with",
    "without",
})  # fmt: skip
_WORD = re.compile(r"[a-z0-9]+")
_EPIC = re.compile(r"\bepic #(\d+)", re.IGNORECASE)


def title_words(title: str) -> frozenset[str]:
    """A title's words in lower case, without punctuation and stop words."""
    return frozenset(word for word in _WORD.findall(title.lower()) if word not in STOP_WORDS)


def same_title(first: str, second: str) -> bool:
    """Whether two titles share at least 80% of the longer one's words."""
    a, b = title_words(first), title_words(second)
    if not a or not b:
        return False
    return len(a & b) >= SAME_SHARE * max(len(a), len(b))


@dataclass(frozen=True)
class Repeat:
    """One newer issue to close, and the older issue it repeats."""

    close: str
    keep: str


def _id_number(external_id: str) -> int:
    digits = external_id.removeprefix("GH-")
    return int(digits) if digits.isdigit() else 0


def _number(issue: BoardIssue) -> int:
    return _id_number(issue.external_id)


def _protected(issue: BoardIssue, running: Collection[str]) -> bool:
    """Whether the issue must stay open: work or a person holds it."""
    held = issue.has_open_pr or issue.has_branch or HUMAN_LABEL in issue.labels
    return held or issue.external_id in running


def _repeats_one_of(issue: BoardIssue, group: list[BoardIssue]) -> bool:
    """Whether the issue's title repeats the title of any issue in the group."""
    return any(same_title(issue.title, other.title) for other in group)


def _with_issue(groups: list[list[BoardIssue]], issue: BoardIssue) -> list[list[BoardIssue]]:
    """The groups after the issue joins every group it repeats, merged into one."""
    joined = [group for group in groups if _repeats_one_of(issue, group)]
    merged = [other for group in joined for other in group] + [issue]
    return [group for group in groups if group not in joined] + [sorted(merged, key=_number)]


def _groups(issues: Sequence[BoardIssue]) -> list[list[BoardIssue]]:
    """Issues whose titles repeat each other, chained, oldest first in each group."""
    groups: list[list[BoardIssue]] = []
    for issue in sorted(issues, key=_number):
        groups = _with_issue(groups, issue)
    return [group for group in groups if len(group) > 1]


def epic_named(body: str) -> int | None:
    """The epic a slice belongs to: the first ``epic #N`` its body names, in any wording.

    The repeats of 25 December wrote it as ``Part of epic #3611``, ``Epic
    #3611, part 4`` and ``Step 4 of epic #3611``.
    """
    found = _EPIC.search(body)
    return int(found.group(1)) if found else None


def _by_epic(issues: Iterable[BoardIssue]) -> dict[int, list[BoardIssue]]:
    epics: dict[int, list[BoardIssue]] = {}
    for issue in issues:
        epic = epic_named(issue.body)
        if epic is not None:
            epics.setdefault(epic, []).append(issue)
    return epics


def repeats(issues: Iterable[BoardIssue], running: Collection[str] = ()) -> list[Repeat]:
    """For each group of repeating titles under one epic: the newer issues to close.

    The oldest issue of a group is kept, whatever holds it. A newer one with
    an open pull request, a running attempt or ``needs:human`` stays open.
    """
    found: list[Repeat] = []
    for members in _by_epic(issues).values():
        for group in _groups(members):
            keep = group[0].external_id
            newer = [other for other in group[1:] if not _protected(other, running)]
            found += [Repeat(other.external_id, keep) for other in newer]
    return sorted(found, key=lambda repeat: _id_number(repeat.close))


class RepeatBoard(Protocol):
    """The part of the board closing a repeat needs."""

    def close_as_not_planned(self, external_id: str, comment: str) -> None:
        """Comment on the issue, then close it as ``not planned``."""
        ...


def close_comment(keep: str) -> str:
    """The comment a closed repeat carries, naming the issue that stays open."""
    number = keep.removeprefix("GH-")
    return f"Closed as a repeat of issue #{number}; reopen it if it says something that issue does not"


def close_repeats(
    issues: Sequence[BoardIssue], board: RepeatBoard, emit: Emit, running: Collection[str] = ()
) -> list[Repeat]:
    """Close at most three repeats on the board, each journaled as ``groom.repeat_closed``.

    A closed issue leaves the open board, so the same round run again finds
    nothing more to close.
    """
    closed = repeats(issues, running)[:MAX_CLOSES]
    for repeat in closed:
        board.close_as_not_planned(repeat.close, close_comment(repeat.keep))
        emit("groom.repeat_closed", {"external_id": repeat.close, "kept": repeat.keep})
    return closed
