"""Which issues keep a delivery window: those with a live attempt (issue #5119).

A window used to stay from an issue's first ``delivery.started`` until its
``cleanup.done``. A delivery that ended any other way (a closed partial pull
request, a refusal, a restart) never wrote ``cleanup.done``, so its window and
its idle shell stayed for good: 1796 of them on 27.12, about 13 GB.

Now an issue keeps its window only while its attempt is live: a live process
holds its claim, or the log shows its session open and still talking. Every
other delivery window is closed on the next pass.
"""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts import attempt_claim

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterable

    from dev_org.core.observe.log.log import LogRecord

#: A session is open from one of these until one of ``_CLOSES``.
_OPENS = frozenset({"delivery.started", "session.started"})
_CLOSES = frozenset(
    {"session.ended", "delivery.finished", "delivery.refused", "issue.closed", "cleanup.done"}
)

#: How long an open session may stay silent before it counts as gone: a
#: restart leaves an open session with nothing behind it.
SILENT_LIMIT = timedelta(hours=1)

#: The moment an unreadable time reads as: older than any limit.
_OLDEST = datetime.min.replace(tzinfo=UTC)


def claimed_issues(root: pathlib.Path, *, alive: Callable[[int], bool] = attempt_claim.pid_alive) -> set[int]:
    """The issue numbers a live process holds a claim on, read from the claims folder."""
    issues: set[int] = set()
    with contextlib.suppress(OSError):
        for path in root.glob("*.json"):
            claim = attempt_claim.read(root, path.stem)
            number = _number(claim.external_id) if claim is not None else None
            if claim is not None and number is not None and alive(claim.pid):
                issues.add(number)
    return issues


def running_issues(records: Iterable[LogRecord], *, now: datetime | None = None) -> set[int]:
    """The issues whose newest session marker opens a session that spoke within the limit."""
    open_state: dict[int, bool] = {}
    newest: dict[int, datetime] = {}
    for record in records:
        if record.issue is None:
            continue
        _note(record, open_state, newest)
    cutoff = (now or datetime.now(UTC)) - SILENT_LIMIT
    return {issue for issue, is_open in open_state.items() if is_open and newest[issue] >= cutoff}


def live_issues(
    records: Iterable[LogRecord],
    claims_root: pathlib.Path,
    *,
    now: datetime | None = None,
    alive: Callable[[int], bool] = attempt_claim.pid_alive,
) -> list[int]:
    """The issues that keep a delivery window: a live claim or a running session, sorted."""
    return sorted(claimed_issues(claims_root, alive=alive) | running_issues(records, now=now))


def _note(record: LogRecord, open_state: dict[int, bool], newest: dict[int, datetime]) -> None:
    """Fold one record into the open state and the newest moment of its issue."""
    issue = record.issue
    if issue is None:
        return
    newest[issue] = max(newest.get(issue, _OLDEST), _moment(record.occurred_at))
    if record.event_type in _OPENS:
        open_state[issue] = True
    elif record.event_type in _CLOSES:
        open_state[issue] = False


def _moment(text: str) -> datetime:
    """The record's time as an aware moment; an unreadable one is the oldest moment."""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return _OLDEST
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _number(external_id: str) -> int | None:
    """The issue number in a claim's ``GH-<n>`` id, or None when it names none."""
    digits = external_id.removeprefix("GH-")
    return int(digits) if digits.isdigit() else None


__all__ = ["SILENT_LIMIT", "claimed_issues", "live_issues", "running_issues"]
