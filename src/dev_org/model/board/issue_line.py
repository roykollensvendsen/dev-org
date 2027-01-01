"""What a pull request's text says about its issue: finished, or still open (issue #3307).

On 23 December PR #3302 ended on both ``Part of #3264`` and ``Closes #3264``,
and asked for a split of an issue its delivery had finished. The draft's text
was written with the first line, and the step that turns a green draft ready
added the second. Now both steps take the last lines from here: a text closes
its issue, or gives the reason the issue stays open, and never both.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.model.board.lifecycle import OUTCOME_PARTIAL, OUTCOME_STOPPED

if TYPE_CHECKING:
    from dev_org.model.board.lifecycle import AttemptOutcome

#: Why an unfinished delivery's issue stays open, as its last lines say it.
NOT_FINISHED = "This change does not finish the issue, which stays open."

#: What follows ``Part of #N`` on an unfinished delivery's last line (GIT-R16).
STAYS_OPEN = ", which stays open."

#: The part of an unfinished delivery's text that says what comes next (GIT-R13).
NEXT_HEADING = "## What happens next"

#: Words only a text that leaves its issue open carries: out of time, or built but not called.
_LEFT_OPEN = ("ran out of time before", "this issue stays open")


def bare_number(issue: str) -> str:
    """The issue's number without the ``GH-`` or ``#`` it may be handed with."""
    return issue.removeprefix("GH-").removeprefix("#")


def last_lines(issue: str, open_because: str = "") -> str:
    """The last lines of a text: ``Closes #N``, or why the issue stays open and ``Part of #N`` (GIT-R16).

    The open line ends ``, which stays open.`` as GIT-R16 writes it; the
    body check and CI read both lines exactly as they stand.
    """
    number = bare_number(issue)
    return f"{open_because}\n\nPart of #{number}{STAYS_OPEN}" if open_because else f"Closes #{number}"


def finished(body: str, closing_line: str) -> str:
    """``body`` as a finished delivery's text: its one issue line is ``closing_line``, at the end.

    What the text said while it was a draft goes: the part about what happens
    next, with its request for a split, and the line that kept the issue open.
    """
    number = re.escape(closing_line.rpartition("#")[2])
    issue_line = re.compile(rf"(Closes|Part of) #{number}(, which stays open\.)?")
    rows = [
        row
        for row in _without_part(body.splitlines(), NEXT_HEADING)
        if row.strip() != NOT_FINISHED and not issue_line.fullmatch(row.strip())
    ]
    text = "\n".join(rows).rstrip()
    return f"{text}\n\n{closing_line}" if text else closing_line


def _without_part(rows: list[str], heading: str) -> list[str]:
    """``rows`` without the part under ``heading``, up to the next heading."""
    kept, inside = [], False
    for row in rows:
        if row.startswith("## "):
            inside = row.strip() == heading
        if not inside:
            kept.append(row)
    return kept


def left_open(body: str) -> bool:
    """Whether ``body`` says its delivery left work behind: out of time, or built but not called."""
    return any(words in body for words in _LEFT_OPEN)


def next_steps(outcome: AttemptOutcome, external_id: str) -> str:
    """What happens next with an unfinished delivery; only a late one with criteria left asks for a split."""
    if outcome.kind == OUTCOME_PARTIAL:
        return _late_end(external_id, all_checked=outcome.all_checked)
    if outcome.kind == OUTCOME_STOPPED:
        return f"The delivery was stopped. Fix the cause, then deliver {external_id} again."
    return (
        "The delivery ended in time, but the local checks failed or a criterion is not proven yet. "
        "This stays a draft until the checks here or a later delivery prove it."
    )


def _late_end(external_id: str, *, all_checked: bool) -> str:
    """A late delivery's next step: a split of what is left, or one more run when nothing is."""
    if all_checked:
        return (
            "The delivery ran out of time with every criterion checked, so nothing is left to split. "
            f"Deliver {external_id} again to finish it."
        )
    return (
        f"The delivery ran out of time before {external_id} was complete. "
        f"Please split {external_id} into smaller, independently deliverable "
        "pieces, then re-deliver each one."
    )


__all__ = [
    "NEXT_HEADING",
    "NOT_FINISHED",
    "STAYS_OPEN",
    "bare_number",
    "finished",
    "last_lines",
    "left_open",
    "next_steps",
]
