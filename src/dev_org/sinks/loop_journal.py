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
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from dev_org import settings
from dev_org.sinks import records as _sinks

if TYPE_CHECKING:
    import pathlib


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
        with _trace().open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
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
    trace = _trace()
    try:
        trace.parent.mkdir(parents=True, exist_ok=True)
        with trace.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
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
