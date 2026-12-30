"""Let one pull request hold every other merge back until it lands (issue #6047).

On 30 December PR #6032 moved 748 test files. It went stale against main
three times while its full CI ran, because the merge pass armed other pull
requests every few minutes. A pull request labelled ``merge:hold-others`` now
keeps the pass from arming any other, so main holds still for it.

The hold ends when that pull request leaves the open list, loses the label,
or has held for :data:`HOLD_LIMIT`. Only one holds at a time: a second one
waits for its turn, and its two hours start when that turn comes.

``holds`` keeps ``<since>`` per pull request, and ``<since>|ended`` once its
time is up, so an old label never starts a second hold. ``waits`` keeps which
holder each waiting pull request was journaled for, so each wait is told once.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.labels import HOLD_OTHERS_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, MutableMapping, Sequence

    from dev_org.core.merge import PullRequest

    Record = Callable[[str, dict[str, object], str], None]

#: How long one pull request may hold the others back.
HOLD_LIMIT = timedelta(hours=2)
_ENDED = "ended"


def held_text(holder: str) -> str:
    """Why a pull request waits while ``holder`` holds the others back."""
    return f"held back until PR #{holder} lands: it carries {HOLD_OTHERS_LABEL}"


def active_holder(holds: Mapping[str, str], now: datetime) -> str:
    """The number of the pull request that holds the others back now; empty when none does."""
    return next((number for number, entry in holds.items() if _still_holds(entry, now)), "")


def tend_hold(
    holds: MutableMapping[str, str], open_prs: Iterable[PullRequest], now: datetime, record: Record
) -> str:
    """End each hold that is over, start the next one waiting, and answer who holds now."""
    labelled = [pr.number for pr in open_prs if _asks_to_hold(pr)]
    _end_gone(holds, labelled, record)
    _end_overdue(holds, now, record)
    holder = active_holder(holds, now)
    return holder or _start_next(holds, labelled, now, record)


def note_held(waits: MutableMapping[str, str], held: Sequence[str], holder: str, record: Record) -> None:
    """Journal why each pull request in ``held`` waits, once for each holder; forget the others."""
    for number in [n for n in waits if n not in held]:
        del waits[number]
    for number in held:
        if waits.get(number) == holder:
            continue
        waits[number] = holder
        reason = held_text(holder)
        record(
            "merge.held_for_other",
            {"pr": number, "holder": holder, "reason": reason},
            f"PR #{number} {reason}",
        )


def _asks_to_hold(pr: PullRequest) -> bool:
    """Whether the pull request carries the label, in any letter case."""
    return HOLD_OTHERS_LABEL in {label.strip().lower() for label in pr.labels}


def _still_holds(entry: str, now: datetime) -> bool:
    """Whether a remembered hold has neither been ended nor run out of time."""
    since, _, ended = entry.partition("|")
    return not ended and now - datetime.fromisoformat(since) < HOLD_LIMIT


def _end_gone(holds: MutableMapping[str, str], labelled: Sequence[str], record: Record) -> None:
    """Forget each pull request that merged, closed or lost the label."""
    for number in [n for n in holds if n not in labelled]:
        if not holds.pop(number).endswith(_ENDED):
            _record_end(number, "it merged, closed or lost the label", record)


def _end_overdue(holds: MutableMapping[str, str], now: datetime, record: Record) -> None:
    """Mark each hold whose time is up, so the label it still carries starts no new one."""
    for number, entry in holds.items():
        if not entry.endswith(_ENDED) and not _still_holds(entry, now):
            holds[number] = f"{entry}|{_ENDED}"
            _record_end(number, "two hours passed", record)


def _start_next(
    holds: MutableMapping[str, str], labelled: Sequence[str], now: datetime, record: Record
) -> str:
    """Start the hold of the first labelled pull request that has not held yet; empty when none waits."""
    number = next((n for n in labelled if n not in holds), "")
    if number:
        holds[number] = now.isoformat()
        record("merge.hold_started", {"pr": number}, f"PR #{number} holds all other merges back")
    return number


def _record_end(number: str, reason: str, record: Record) -> None:
    """Write down that a hold is over, and why."""
    payload: dict[str, object] = {"pr": number, "reason": reason}
    record("merge.hold_ended", payload, f"PR #{number} no longer holds other merges back: {reason}")
