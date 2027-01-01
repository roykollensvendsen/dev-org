"""How an attempt that used its engine time ends (DEL-R6, DEL-R12).

When the engine's time is used up, dev-org ends the session, commits the
engine's work, runs the local checks and pushes the branch whatever their
result. This module decides what that end is: a branch with no change at
all ends ``FAILED`` ``no_change``; any other branch opens a draft pull
request labelled ``partial`` and ``needs:split``, starts no further
attempt, and asks the operator to approve a split that says whether the
checks passed. The draft's text holds no closing word before the issue's
number in any sentence, because GitHub's keyword rule does not read a
"not" in front of it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: The labels an out-of-time draft carries.
PARTIAL_LABELS = ("partial", "needs:split")

#: A closing word followed, anywhere later in the same sentence, by an issue number.
_CLOSING_IN_SENTENCE = re.compile(
    r"(?i)\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\b[^.!?\n]*?#[0-9]+",
)


@dataclass(frozen=True)
class PartialEnd:
    """What an out-of-time attempt ends as, and what it asks."""

    outcome: str
    reason: str
    labels: tuple[str, ...]
    retry: bool
    question: str | None


def closing_sentences(body: str) -> list[str]:
    """Every sentence in ``body`` where a closing word comes before an issue number."""
    return [match.group(0) for match in _CLOSING_IN_SENTENCE.finditer(body)]


def body_keeps_issue_open(body: str) -> bool:
    """Whether ``body`` would leave its issue open when merged (DEL-R6)."""
    return not closing_sentences(body)


def split_question(number: int, *, checks_passed: bool) -> str:
    """The question to the operator: approve a split, saying how the checks went."""
    checks = "the local checks passed" if checks_passed else "the local checks failed"
    return f"Issue #{number} used its engine time; {checks}. Approve a split of the rest into smaller issues?"


def out_of_time_end(number: int, *, changed: bool, checks_passed: bool) -> PartialEnd:
    """The end of an attempt that used its engine time (DEL-R12)."""
    if not changed:
        return PartialEnd("FAILED", "no_change", (), retry=True, question=None)
    return PartialEnd(
        "partial",
        "out_of_time",
        PARTIAL_LABELS,
        retry=False,
        question=split_question(number, checks_passed=checks_passed),
    )


__all__ = [
    "PARTIAL_LABELS",
    "PartialEnd",
    "body_keeps_issue_open",
    "closing_sentences",
    "out_of_time_end",
    "split_question",
]
