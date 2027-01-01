"""Whether the issue's criteria changed after the attempt started (BOARD-R42, GIT-R13).

An attempt works from the issue's words as they were when it started. When
someone edits the criteria midway, the pull request must say so, or its
reader compares the change with criteria the worker never saw. The body
reads the issue again as it is written; this module compares the two sets of
criteria and words the one line ``## Acceptance criteria`` opens with.

Only the criteria's words count: a new sentence elsewhere in the issue, or a
ticked box, leaves them as they were and adds no line.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from dev_org.model.slices.slice_parser import parse_slice

if TYPE_CHECKING:
    from collections.abc import Mapping

    from dev_org.core.delivery.steps.delivery.ports import DeliveryGateway

__all__ = ["NOT_COMPARED", "changed_note", "criteria_words", "reread_note"]

#: The operator's zone, in which the line reads its time (GIT-R12).
_OSLO_TZ = ZoneInfo("Europe/Oslo")

#: The line when the issue could not be read again, so nothing was compared.
NOT_COMPARED = "The issue's criteria could not be compared: the issue could not be read again."


def criteria_words(body: str) -> tuple[str, ...]:
    """The criteria's words in order, without their boxes, so a tick changes nothing."""
    return tuple(" ".join(item.text.split()) for item in parse_slice(body).criteria)


def _when(revision: object, now: datetime) -> str:
    """The edit's time as ``HH:MM`` in Oslo, read from the issue's revision, else ``now``."""
    try:
        at = datetime.fromisoformat(str(revision))
    except ValueError:
        at = now
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return at.astimezone(_OSLO_TZ).strftime("%H:%M")


def changed_note(started: str, current: Mapping[str, object], *, attempt: int, now: datetime) -> str:
    """The opening line for changed criteria, or empty when they are as the attempt found them."""
    if criteria_words(started) == criteria_words(str(current.get("body") or "")):
        return ""
    when = _when(current.get("revision"), now)
    return f"The issue's criteria changed at {when}, after attempt {attempt} started."


def reread_note(
    board: DeliveryGateway, external_id: str, started: str, *, attempt: int, now: datetime
) -> str:
    """Read the issue again and word the note; an issue that cannot be read gives ``NOT_COMPARED``.

    The pull request opens either way: a failed read never stops the delivery.
    """
    try:
        current = board.read_issue(external_id)
    except RuntimeError, OSError, ValueError, KeyError, TimeoutError:
        return NOT_COMPARED
    return changed_note(started, current, attempt=attempt, now=now)
