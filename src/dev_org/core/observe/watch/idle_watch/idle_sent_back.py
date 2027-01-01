"""Name the sent-back pull requests an idle spell's waiting issues hold (issue #4006, epic #3611).

On 23 December PR #3345 and PR #3358 were sent back for rework while their
issues waited for a split, and lanes stood idle for eleven hours (issue
#3541). The pick's skip reasons named neither pull request, so the spell the
idle watch recorded did not say what it waited on. This keeps each issue's
last sent-back pull request from the loop's own send-back records, so the
watch's ``flow.idle`` can name them; a pick of the issue forgets it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.model.results.sent_back import CONFLICT_EVENT, LIKENESS_EVENT, REVIEW_EVENT

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: The loop's records of a pull request sent back to its engine.
SEND_BACK_EVENTS = frozenset({REVIEW_EVENT, CONFLICT_EVENT, LIKENESS_EVENT})


def note_sent_back(sent: dict[str, str], event_type: str, payload: Mapping[str, object]) -> None:
    """Remember an issue's sent-back pull request, or forget it once the issue is picked."""
    key = str(payload.get("external_id") or "")
    if not key:
        return
    if event_type == "loop.picked":
        sent.pop(key, None)
        return
    pr = str(payload.get("pr") or "").removeprefix("#")
    if event_type in SEND_BACK_EVENTS and pr:
        sent[key] = pr


def sent_back_named(sent: Mapping[str, str], waiting: Iterable[str]) -> list[str]:
    """The waiting issues' sent-back pull requests, as ``PR #N``, in number order."""
    numbers = {sent[key] for key in waiting if key in sent}
    return [f"PR #{pr}" for pr in sorted(numbers, key=lambda pr: (len(pr), pr))]


__all__ = ["SEND_BACK_EVENTS", "note_sent_back", "sent_back_named"]
