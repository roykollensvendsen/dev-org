"""Same-title repeats: a drafted slice that says what an open issue already says.

Issue #4082: on 25 December the board held several open issues under one
epic with nearly the same title, such as issue #3956 and issue #4001, because
the refill only knew a repeat by its files. A draft is now also a repeat when
its title, in lower case with stop words and punctuation removed, shares at
least :data:`SAME_TITLE_SHARE` of its words with an open issue under the same
epic, whatever that issue's labels and whether or not it is being delivered.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.model.board.board import BoardIssue

#: The share of a draft's title words an open issue's title must hold for the draft to be a repeat.
SAME_TITLE_SHARE: Final = 0.8

_STOP_TEXT: Final = (
    "a an and are as at be by can for from has have in is it its of on only or so that the their "
    "then there this to was we when where which while who will with you your"
)
#: Words that carry no intent of their own, so they never make two titles alike.
STOP_WORDS: Final = frozenset(_STOP_TEXT.split(" "))

_WORD: Final = re.compile(r"[a-z0-9]+")
_EPIC: Final = re.compile(r"\bepic #(\d+)", re.IGNORECASE)


def title_words(title: str) -> frozenset[str]:
    """The words of a title that carry its intent: lower case, no punctuation, no stop words."""
    return frozenset(_WORD.findall(title.lower())) - STOP_WORDS


def same_title(draft: str, other: str) -> bool:
    """Whether the title ``other`` holds at least the set share of the words of the title ``draft``."""
    words = title_words(draft)
    return bool(words) and len(words & title_words(other)) >= SAME_TITLE_SHARE * len(words)


def epics_named(body: str) -> frozenset[str]:
    """The epic numbers an issue body names, as in ``Part of epic #3611`` or ``Epic #3611, part 4``."""
    return frozenset(_EPIC.findall(body))


def title_repeat(epic: str, title: str, issues: Iterable[BoardIssue]) -> str | None:
    """The number of the open issue under the epic ``epic`` whose title the draft's title repeats, or None."""
    number = epic.lstrip("#").removeprefix("GH-")
    if not number:
        return None
    for issue in issues:
        if number in epics_named(issue.body) and same_title(title, issue.title):
            return issue.external_id.removeprefix("GH-")
    return None
