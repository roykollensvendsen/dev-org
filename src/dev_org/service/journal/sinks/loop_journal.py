"""Journal records for the loop's refusals and a delivery's early ends (issue #2267).

The loop and the delivery entry journal a refused delivery, a delivery that
ended before a pull request, and a recreated shared checkout to the follow
trace, shaped like the loop's own events so ``follow``, ``status`` and
``health`` read them in the same rows. Every write is best-effort (A28): a
failed journal write never changes the refusal or the delivery.
"""

from __future__ import annotations

import contextlib
import json
import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from dev_org.foundation.state.trace_file import append_record
from dev_org.service import settings
from dev_org.service.journal.sinks import records as _sinks

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable


class _Diagnosis(Protocol):
    """The three fields of a refusal and the issue it names (the delivery's ``DeliveryRefusal``)."""

    @property
    def external_id(self) -> str: ...

    def to_dict(self) -> dict[str, str]: ...


class _Refused(Protocol):
    """A refused delivery carrying its diagnosis (the delivery's ``DeliveryRefusedError``)."""

    @property
    def refusal(self) -> _Diagnosis: ...


def _trace() -> pathlib.Path:
    """The follow trace the loop, the engine and these records append to."""
    return settings.CONFIG_DIR / "follow.jsonl"


def _task_id(external_id: object) -> str:
    """The follow task id (``t-GH-N``) for an issue id, or empty when there is none."""
    number = str(external_id or "").removeprefix("GH-")
    return f"t-GH-{number}" if number else ""


def journal_loop_failed(refusal: _Refused) -> None:
    """Journal one refused delivery to the follow trace and the log, best-effort (t-GH-615).

    Writes the ``loop.failed`` record the view reads back with the refusal's
    three fields (``error``, ``why``, ``next``), shaped exactly like the loop
    writer's own record so it merges into one work-view row. The one-shot
    ``dev-org deliver`` path journals here so a lone refusal is observable in
    ``dev-org status``/``health`` after the fact, and ``dev-org log`` prints the
    same cause and next step (LOG-R28).
    """
    record: dict[str, object] = {
        "event_type": "loop.failed",
        "task_id": _task_id(refusal.refusal.external_id),
        "title": str(refusal.refusal.external_id or ""),
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {
            "external_id": refusal.refusal.external_id,
            **refusal.refusal.to_dict(),
        },
    }
    try:
        append_record(_trace(), record)
    except OSError:
        return
    _sinks.log_store_writer()(record)


def journal_trace_record(record: dict[str, object]) -> None:
    """Append one record to the follow trace and, best-effort, the durable log.

    The record is shaped exactly like the loop's own events (t-GH-848). The
    durable log gets the same record when it is reachable; when it is not, the
    trace alone stays the recovery copy. A refusal also reaches the log store,
    where ``dev-org log`` prints its cause and next step (LOG-R28).
    """
    try:
        append_record(_trace(), record)
    except OSError:
        return
    if record.get("event_type") == "delivery.refused":
        _sinks.log_store_writer()(record)
    durable = _sinks.durable_event_sink()
    if durable is not None:
        # A durable-log write never fails the delivery.
        with contextlib.suppress(Exception):
            durable(record)


def journal_delivery_ended(
    external_id: str,
    reason: str,
    *,
    why: str | None = None,
    next_step: str | None = None,
) -> None:
    """Journal one delivery that ended before a pull request, so the watch sees it.

    A delivery that ends before the engine starts (a missing shared checkout,
    a runner failure, a lease held elsewhere) writes the same ``delivery.ended``
    event the runner writes for an in-run end (t-GH-851). ``why`` and
    ``next_step`` ride along when an operator can act on the failure.
    """
    payload: dict[str, object] = {
        "issue": external_id,
        "attempt": 1,
        "step": "start",
        "reason": reason,
        "pr": None,
        "pr_opened": False,
    }
    if why is not None:
        payload["why"] = why
    if next_step is not None:
        payload["next"] = next_step
    journal_trace_record(
        {
            "event_type": "delivery.ended",
            "task_id": _task_id(external_id),
            "title": external_id,
            "source": "dev-org-loop",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": payload,
        }
    )


#: How much of the trace's end is read for the loop's open starts; a day's trace passes 400 MB.
_TRACE_TAIL_BYTES = 4_000_000


def _pid_alive(pid: int) -> bool:
    """Whether a process with this id still runs; one we may not signal still runs."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _loop_lines(trace: pathlib.Path) -> list[dict[str, Any]]:
    """The loop's own ``loop.`` events at the trace's end, oldest first."""
    try:
        with trace.open("rb") as handle:
            handle.seek(max(0, handle.seek(0, os.SEEK_END) - _TRACE_TAIL_BYTES))
            lines = handle.read().splitlines()
    except OSError:
        return []
    events = []
    for line in lines:
        with contextlib.suppress(ValueError):
            record = json.loads(line)
            if _is_loop_event(record):
                events.append(record)
    return events


def _is_loop_event(record: object) -> bool:
    """Whether one trace record is a loop's own ``loop.`` event."""
    if not isinstance(record, dict) or record.get("source") != "dev-org-loop":
        return False
    return str(record.get("event_type")).startswith("loop.")


def _closed_pids(record: dict[str, Any]) -> list[int] | None:
    """The processes whose start a record closes; None when it names none.

    A loop's own stop names its ``pid``; a lost loop's stop also lists in
    ``closes`` every lost process it ends.
    """
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return None
    named = [payload.get("pid"), *(payload.get("closes") or [])]
    pids = [pid for pid in named if isinstance(pid, int)]
    return pids or None


def _open_starts(events: list[dict[str, Any]]) -> set[int]:
    """The processes whose ``loop.started`` no ``loop.stopped`` has closed.

    A stop closes the starts of the processes it names; a stop naming none
    closes every start before it, as the trace's older records did. A start
    naming no process cannot be matched, so it is left out.
    """
    open_pids: set[int] = set()
    for record in events:
        kind = record.get("event_type")
        pids = _closed_pids(record)
        if kind == "loop.started":
            open_pids.update(pids or [])
        elif kind == "loop.stopped" and pids is None:
            open_pids.clear()
        elif kind == "loop.stopped":
            open_pids.difference_update(pids or [])
    return open_pids


def lost_loop_stop(
    trace: pathlib.Path | None = None, alive: Callable[[int], bool] = _pid_alive
) -> dict[str, object] | None:
    """The ``loop.stopped`` payload a lost loop never wrote, or None (DEL-R17, issue #5888).

    A loop whose start has no stop after it, and whose process is gone,
    ended without a stop request. The new loop writes this payload before
    its own start, with the time of the old loop's last event and the cause
    ``lost``. A draining loop that still runs is not lost.
    """
    events = _loop_lines(trace or _trace())
    lost = sorted(pid for pid in _open_starts(events) if not alive(pid))
    if not lost:
        return None
    return {
        "reason": "lost",
        "ran_s": None,
        "last_event_at": str(events[-1].get("occurred_at") or ""),
        "runs_on": [],
        "pid": lost[-1],
        "closes": lost,
    }


def journal_checkout_recreated(external_id: str, workspace: pathlib.Path, repo: str) -> None:
    """Journal one shared-checkout recreation to the trace (t-GH-848).

    The trace keeps the repair, so ``follow`` shows the delivery did not
    silently start on an empty tree.
    """
    journal_trace_record(
        {
            "event_type": "delivery.checkout_recreated",
            "task_id": _task_id(external_id),
            "title": external_id,
            "source": "dev-org-loop",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": {
                "external_id": external_id,
                "workspace": str(workspace),
                "repo": repo,
                "text": "the shared delivery checkout was recreated from the repository",
            },
        }
    )
