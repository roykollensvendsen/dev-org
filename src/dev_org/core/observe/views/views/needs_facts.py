"""The facts of one delivery that its window's needs block is built from.

:mod:`dev_org.core.observe.views.views.needs` turns these facts into the header's rows,
the needs block and the next row. This module only gathers them from the
log's records, one small function per kind of fact (issue #2531).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.observe.views.views.issue_state import issue_state
from dev_org.core.observe.views.views.text import clean_text

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from dev_org.core.observe.log.log import LogRecord

_PR_TEXT = re.compile(r"#(\d+)")


@dataclass(frozen=True)
class _Facts:
    """What one issue's records, and the loop's, say about the delivery."""

    state: str
    need_kind: str | None
    started: LogRecord | None
    finished: LogRecord | None
    open_ask: LogRecord | None
    current_attempt: int | None
    failures: int
    of_limit: int
    pr_number: int | None
    protected: bool
    engine_done: bool
    pause: LogRecord | None
    loop_stopped: bool


def _payload_str(record: LogRecord, key: str) -> str | None:
    """One payload field as text, cleaned; None when it is not text or is empty."""
    value = record.payload.get(key)
    if not isinstance(value, str):
        return None
    text = clean_text(value).strip()
    return text or None


def _payload_int(record: LogRecord, key: str) -> int | None:
    """One payload field as a whole number; None when it is not one."""
    value = record.payload.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _issue_records(records: Sequence[LogRecord], issue: int) -> list[LogRecord]:
    """One issue's own records, in log order."""
    return [record for record in records if record.issue == issue]


def _last_of(issue_records: Sequence[LogRecord], event_type: str) -> LogRecord | None:
    """The newest record of one event type, if the issue has one."""
    for record in reversed(issue_records):
        if record.event_type == event_type:
            return record
    return None


def _current_attempt(started: LogRecord | None, issue_records: Sequence[LogRecord]) -> int | None:
    """The attempt the newest start names, else the newest attempt any record names."""
    if started is not None and started.attempt is not None:
        return started.attempt
    for record in reversed(issue_records):
        if record.attempt is not None:
            return record.attempt
    return None


def _open_ask(issue_records: Sequence[LogRecord]) -> LogRecord | None:
    """The newest unanswered ``NEEDS YOU`` of the issue, if one waits."""
    answered = {
        record.payload.get("asked_event")
        for record in issue_records
        if record.event_type == "operator.answered"
    }
    open_asks = [
        record
        for record in issue_records
        if record.event_type == "operator.asked" and record.event_id not in answered
    ]
    return open_asks[-1] if open_asks else None


def _loop_pause(records: Sequence[LogRecord]) -> LogRecord | None:
    """The open ``LOOP PAUSED`` record, if the loop stands paused."""
    pause: LogRecord | None = None
    for record in records:
        if record.event_type == "loop.paused":
            pause = record
        elif record.event_type in {"loop.resumed", "loop.stopped"}:
            pause = None
    return pause


def _loop_stopped(records: Sequence[LogRecord]) -> bool:
    """Whether the loop stands stopped, as the operator asked."""
    stopped = False
    for record in records:
        if record.event_type == "loop.started":
            stopped = False
        elif record.event_type == "loop.stopped":
            stopped = True
    return stopped


def _pr_number(issue_records: Sequence[LogRecord]) -> int | None:
    """The pull request number the newest ``PR opened`` names."""
    record = _last_of(issue_records, "pr.opened")
    if record is None:
        return None
    number = _payload_int(record, "pr")
    if number is not None:
        return number
    match = _PR_TEXT.search(record.text)
    return int(match.group(1)) if match is not None else None


def _is_protected(issue_records: Sequence[LogRecord]) -> bool:
    """Whether a pull request of the issue waits on a protected class."""
    for record in issue_records:
        if record.event_type == "pr.blocked" and _payload_str(record, "reason") == "protected":
            return True
        labels = record.payload.get("labels") if record.event_type == "pr.opened" else None
        if isinstance(labels, list) and any(
            isinstance(label, str) and "protected" in label for label in labels
        ):
            return True
    return False


def _engine_done(issue_records: Sequence[LogRecord], current: int | None) -> bool:
    """Whether the engine's session of the current attempt has ended."""
    return any(record.event_type == "session.ended" and record.attempt == current for record in issue_records)


def _outcome(record: LogRecord | None) -> object:
    """The outcome a finished record names; None without a record."""
    return record.payload.get("outcome") if record is not None else None


def _started_int(started: LogRecord | None, key: str) -> int | None:
    """One whole-number field of the attempt's start, None without a start."""
    return _payload_int(started, key) if started is not None else None


def _failures_of(
    started: LogRecord | None, issue_records: Sequence[LogRecord], current: int | None
) -> tuple[int, int]:
    """The failed attempts counted apart, and the limit they count against.

    The count is the failures the current attempt's start recorded, plus
    its own failed end when it has one; the finished records of the whole
    delivery say the same, and the larger reading stands so a fixture that
    carries only the start still counts right (the vocabulary).
    """
    finished = [record for record in issue_records if record.event_type == "delivery.finished"]
    latest = finished[-1] if finished else None
    own = int(_outcome(latest) == "failed" and latest is not None and latest.attempt == current)
    counted = sum(1 for record in finished if _outcome(record) == "failed")
    base = _started_int(started, "failures") or 0
    return max(base + own, counted), _started_int(started, "of") or 3


def _state_from_base(base: str, outcome: object, *, used_up: bool) -> tuple[str, str | None]:
    """The state and need when no merge closed the issue and no ask waits."""
    if outcome == "partial":
        return "partial", "split"
    if base == "failed" and used_up and outcome == "failed":
        # Three of three failed: needs you, of the kind stopped (the vocabulary).
        return "needs you", "stopped"
    if base == "partial":
        return "partial", "split"
    return base, None


def _state_and_need(
    issue_records: Sequence[LogRecord], ask: LogRecord | None, *, used_up: bool, read_at: datetime
) -> tuple[str, str | None]:
    """The delivery's state word and what it needs of the operator, if anything."""
    if any(record.event_type in {"pr.merged", "issue.closed"} for record in issue_records):
        return "done", None
    if ask is not None:
        kind = _payload_str(ask, "kind") or "question"
        return ("partial" if kind == "split" else "needs you"), kind
    base = issue_state(issue_records, read_at=read_at) if issue_records else "ready"
    finished = _last_of(issue_records, "delivery.finished")
    return _state_from_base(base, _outcome(finished), used_up=used_up)


def _facts(records: Sequence[LogRecord], issue_records: Sequence[LogRecord], *, read_at: datetime) -> _Facts:
    """The state of one delivery, from its records and the loop's."""
    started = _last_of(issue_records, "delivery.started")
    current = _current_attempt(started, issue_records)
    failures, of_limit = _failures_of(started, issue_records, current)
    ask = _open_ask(issue_records)
    state, need_kind = _state_and_need(issue_records, ask, used_up=failures >= of_limit, read_at=read_at)
    return _Facts(
        state=state,
        need_kind=need_kind,
        started=started,
        finished=_last_of(issue_records, "delivery.finished"),
        open_ask=ask,
        current_attempt=current,
        failures=failures,
        of_limit=of_limit,
        pr_number=_pr_number(issue_records),
        protected=_is_protected(issue_records),
        engine_done=_engine_done(issue_records, current),
        pause=_loop_pause(records),
        loop_stopped=_loop_stopped(records),
    )
