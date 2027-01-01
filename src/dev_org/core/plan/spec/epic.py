"""Epic progress: keep an epic's progress block true (BOARD-R33 to R35).

An epic is an issue labelled ``type:epic`` and nothing else (BOARD-R32).
Its children are the issues whose first line names it (``Part of epic
#<n>``), less those closed as not planned. dev-org keeps the epic's
progress block true: the bold ``<done> of <total> done`` line, then
``Last change on <date> at <time> <zone>:`` and what changed, then one
box per child in number order — all inside the epic's two markers, and
nowhere else.

This module owns only that decision and its text. It knows the
:class:`EpicBoard` contract and nothing about a concrete board, adapter,
or engine (ADR-DEV-011, ADR-DEV-012): choosing the GitHub adapter is the
caller's job. dev-org never closes or reopens an epic (BOARD-R35); when
the last child is done it writes the ``epic-done`` comment once and says
so in the progress line, and leaves the closing to the operator.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.merge.gate.comments import format_absolute_time, marker_for

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from datetime import datetime

#: The first marker of the progress block: below it the operator's words
#: stand, there is only the operator's body above it (BOARD-E3).
START_MARKER = "<!-- devorg:progress -->"

#: The second marker: everything dev-org writes goes between the two.
END_MARKER = "<!-- /devorg:progress -->"

#: How many open children an epic's list holds at most (BOARD-R34).
CAP = 8

#: The bold opening of an epic's progress line (BOARD-E3).
#: ``{done} of {done} done`` fills it.

#: A child whose first line names the epic: ``Part of epic #<n>``.
_EPIC_LINE = re.compile(r"^Part of epic #(\d+)$")

#: One child's box in the progress block: whether it is ticked, and its number.
_BOX = re.compile(r"^- \[([ xX])\] #(\d+)\b", re.MULTILINE)

#: The kind of the closing note dev-org writes when every child is done.
EPIC_DONE = "epic-done"

#: The number of a closed-as-not-planned child issue, which leaves the epic.
NOT_PLANNED = "not_planned"


@runtime_checkable
class EpicBoard(Protocol):
    """The board surface the progress decision needs, and nothing more.

    A child is an issue row with at least the fields the progress block
    reads. ``closed_as`` is ``"completed"``, ``"not_planned"``, or
    ``None`` while the issue is open.
    """

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return one issue with its title, body, labels and closed state."""
        ...

    def issue_comments(self, external_id: str) -> list[str]:
        """Return the issue's comment bodies in the order they were written."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Update the owned fields of one issue (here: its body)."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on an issue."""
        ...


@dataclass(frozen=True)
class Child:
    """One child of an epic, as its progress block lists it."""

    issue: int
    title: str
    done: bool


def child_issue(row: dict[str, object]) -> int | None:
    """The epic a child issue names on its first line, or None.

    A child is an issue whose first line is exactly ``Part of epic #<n>``
    (BOARD-R33). An issue naming no epic, or an epic naming an epic, is
    not a child.
    """
    body = str(row.get("body") or "")
    for line in body.splitlines():
        if not line.strip():
            continue
        match = _EPIC_LINE.match(line.strip())
        if match is not None:
            return int(match.group(1))
        return None
    return None


def children_from(
    rows: Iterable[dict[str, object]],
    *,
    epic: int,
) -> list[Child]:
    """The epic's children in number order, less those not planned.

    A child names the epic on its first line and was not closed as not
    planned (BOARD-R33). A child closed as ``completed`` — or whose state
    reads closed without a not-planned reason — counts as done; an open
    child as not. ``closed_as`` and ``state`` are read from the row so
    both the GitHub adapter and the local board double agree.
    """
    found: list[Child] = []
    for row in rows:
        number = child_issue(row)
        if number != epic:
            continue
        label = str(row.get("external_id") or "")
        try:
            issue_number = int(label)
        except ValueError:
            continue
        closed_as = str(row.get("closed_as") or "").casefold()
        state = str(row.get("state") or "").casefold()
        if closed_as == NOT_PLANNED:
            continue
        done = closed_as == "completed" or state in ("closed", "completed", "done")
        found.append(
            Child(
                issue=issue_number,
                title=str(row.get("title") or ""),
                done=done,
            )
        )
    found.sort(key=lambda child: child.issue)
    return found


def counts(children: Sequence[Child]) -> tuple[int, int, int]:
    """The progress line's counts: ``(done, total, open)``."""
    total = len(children)
    done = sum(1 for child in children if child.done)
    return done, total, total - done


# -- markers ---------------------------------------------------------------


def marker_state(body: str) -> str:
    """How the epic body's markers stand: ``"ok"``, ``"none"`` or ``"broken"``.

    A body with exactly one marker cannot be written into safely: dev-org
    must know where its block ends, and asked the operator to mend it. With
    one marker only (either one) dev-org writes nothing (BOARD-R33).
    """
    has_start = START_MARKER in body
    has_end = END_MARKER in body
    if has_start and has_end and body.index(START_MARKER) < body.index(END_MARKER):
        return "ok"
    if has_start or has_end:
        return "broken"
    return "none"


# -- the progress block ----------------------------------------------------


def render_progress_line(  # noqa: PLR0913 - an epic's own facts; keyword-only callers
    done: int,
    total: int,
    *,
    open_count: int,
    cap: int = CAP,
    when: datetime,
    change: str,
    closing: bool = False,
) -> str:
    """The bold first line of the progress block (BOARD-E3, R34, R35).

    ``**<done> of <total> done.**`` opens it. Above the cap the count of
    open children stands before ``Last change`` (BOARD-R34); when every
    child is done, ``Closing the epic is yours.`` stands there (BOARD-R35).
    ``change`` is the whole clause after ``Last change``, as BOARD-R33
    writes it: ``#11 is done.``, ``#12 was added.``, ``#13 was
    reopened.`` or ``#14 left the epic.``
    """
    count, *over = progress_count_words(done, total, open_count=open_count, cap=cap)
    after = ["Closing the epic is yours."] if closing else over
    lead = " ".join([f"**{count}**", *after])
    when_text = format_absolute_time(when)
    return f"{lead} Last change on {when_text}: {change}"


def progress_count_words(done: int, total: int, *, open_count: int, cap: int = CAP) -> list[str]:
    """The sentences that count an epic's children (BOARD-R34, BOX-R5).

    ``1 of 10 done.`` always; ``9 open, over the cap of 8.`` follows only
    above the cap. The progress line and ``dev-org show`` both take their
    words from here, so the two surfaces never tell the count differently.
    """
    words = [f"{done} of {total} done."]
    if open_count > cap:
        words.append(f"{open_count} open, over the cap of {cap}.")
    return words


def render_progress_block(
    children: Sequence[Child],
    *,
    when: datetime,
    change: str,
    cap: int = CAP,
    closing: bool = False,
) -> str:
    """The whole progress block: heading, one line, and one box per child.

    The block is what dev-org writes between its two markers (BOARD-E3):
    the ``## Progress`` heading, a blank line, the progress line, a blank
    line, then one box per child in number order: ``- [x] #11 The cart
    total includes shipping`` for a done child, ``- [ ] #12 ...`` for one
    still open. ``closing`` is True once every child is done, so the
    progress line reads that the closing is the operator's.
    """
    done, total, open_count = counts(children)
    line = render_progress_line(
        done,
        total,
        open_count=open_count,
        cap=cap,
        when=when,
        change=change,
        closing=closing,
    )
    ordered = sorted(children, key=lambda child: child.issue)
    boxes = [f"- [{'x' if child.done else ' '}] #{child.issue} {child.title}" for child in ordered]
    # The heading stands inside the two markers, so a phone shows it under
    # the block; the operator's body above the first marker is untouched.
    return "\n".join(["## Progress", "", line, "", *boxes])


def insert_progress_block(body: str, block: str) -> str:
    """The epic body with the progress block standing between its markers.

    A body that has its two markers keeps everything else and replaces only
    the text between them with ``block`` (BOARD-R33: dev-org changes only
    its own block). A body with no markers gets them, with the block, at
    its end, once. A body with only one marker cannot be mended and is left
    alone; the caller reports the broken markers instead.
    """
    state = marker_state(body)
    if state == "broken":
        return body
    block_text = f"{block}\n"
    if state == "ok":
        start = body.index(START_MARKER)
        end = body.index(END_MARKER)
        return f"{body[: start + len(START_MARKER)]}\n{block_text}{body[end:]}"
    separator = "" if body.endswith("\n") else "\n"
    return f"{body}{separator}{START_MARKER}\n{block_text}{END_MARKER}\n"


def has_epic_done(comments: Sequence[str]) -> bool:
    """Whether the ``epic-done`` note stands on the epic (written once)."""
    for comment in comments:
        lines = [line.strip() for line in comment.splitlines() if line.strip()]
        if lines and lines[-1] == marker_for(EPIC_DONE):
            return True
    return False


#: The bold opening of the closing note (BOARD-R35's table).
def render_epic_done_comment(epic: int, *, total: int, note: str | None = None) -> str:
    """The ``epic-done`` comment of BOARD-R35: every child is done.

    ``**All 6 slices are done.**`` for several slices, ``**The one slice
    is done.**`` for one; then the sentence that hands the closing to the
    operator, and the hidden ``<!-- devorg:epic-done -->`` line. dev-org
    never closes or reopens an epic itself (BOARD-R35).
    """
    first = "**The one slice is done.**" if total == 1 else f"**All {total} slices are done.**"
    sentence = note or f"Closing epic #{epic} is yours."
    return f"{first} {sentence}\n\n{marker_for(EPIC_DONE)}\n"


# -- what changed since the block was written (BOARD-R33) -------------------


def _listed(body: str) -> dict[int, bool]:
    """The children the epic's progress block lists now, each with whether its box is ticked."""
    if marker_state(body) != "ok":
        return {}
    block = body[body.index(START_MARKER) : body.index(END_MARKER)]
    return {int(number): tick != " " for tick, number in _BOX.findall(block)}


def _event(number: int, *, was_done: bool | None, is_done: bool | None) -> str:
    """What happened to one child, as BOARD-R33 words it; empty when nothing did.

    ``None`` means the child is not in the epic: not listed before, or gone now.
    """
    if was_done == is_done:
        return ""
    if is_done is None:
        return f"#{number} left the epic."
    if is_done:
        return f"#{number} is done."
    return f"#{number} was added." if was_done is None else f"#{number} was reopened."


def last_change(body: str, children: Sequence[Child]) -> str:
    """What happened to the epic's children since its block was written; empty when nothing did.

    The block itself is the memory: its boxes are compared with the children
    as they stand, so a restarted loop still sees what it missed. An epic
    with no list yet names only its newest child. Broken markers give an
    empty answer, for dev-org writes nothing there.
    """
    if marker_state(body) == "broken":
        return ""
    before = _listed(body)
    now = {child.issue: child.done for child in children}
    numbers = sorted(before.keys() | now.keys())
    if not before:
        numbers = numbers[-1:]
    events = [_event(number, was_done=before.get(number), is_done=now.get(number)) for number in numbers]
    return " ".join(event for event in events if event)


# -- the write decision (BOARD-R33 to R35) ---------------------------------


def decide_epic_update(
    board: EpicBoard,
    *,
    epic: int,
    rows: Iterable[dict[str, object]],
    when: datetime,
    cap: int = CAP,
) -> str:
    """Bring one epic up to date at this look, and return a report line.

    Computes the children, keeps the progress block true between the two
    markers (BOARD-R33, R34), writes the ``epic-done`` note once when the
    last child is done (BOARD-R35), and never closes or reopens the epic.
    The epic is read again here, so the caller may ask on an older copy.
    When no child changed nothing is written and the answer is empty. The
    note is written before the block: if either write fails, the block still
    shows the old list, so the next look tries again.
    """
    children = children_from(rows, epic=epic)
    done, total, _open = counts(children)
    closing = total > 0 and done == total
    body = str(board.read_issue(str(epic)).get("body") or "")
    state = marker_state(body)
    if state == "broken":
        return f"epic #{epic}: the progress markers are broken; dev-org writes nothing"
    change = last_change(body, children)
    if not change:
        return ""
    block = render_progress_block(children, when=when, change=change, cap=cap, closing=closing)
    written = []
    if closing and not has_epic_done(board.issue_comments(str(epic))):
        comment = render_epic_done_comment(epic, total=total)
        board.add_issue_comment(str(epic), comment)
        written.append("epic-done")
    board.update_issue(str(epic), {"body": insert_progress_block(body, block)})
    parts = [f"epic #{epic}: progress {done} of {total}"]
    if written:
        parts.append(", wrote " + " and ".join(written))
    elif state == "none":
        parts.append(", added the progress block once")
    return "".join(parts) + "."


__all__ = [
    "CAP",
    "END_MARKER",
    "EPIC_DONE",
    "NOT_PLANNED",
    "START_MARKER",
    "Child",
    "child_issue",
    "children_from",
    "counts",
    "decide_epic_update",
    "has_epic_done",
    "insert_progress_block",
    "last_change",
    "marker_state",
    "progress_count_words",
    "render_epic_done_comment",
    "render_progress_block",
    "render_progress_line",
]
