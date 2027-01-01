"""The loop's journal: where each choice and result of the board loop is written (A28).

The work command, the one look of ``dev-org start --once`` and the loop's own
clean-up all write through this one sink. It needs only the settings and the
sinks, so a caller gets it without the loop's merge pass (issue #4488).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.foundation.state.trace_file import append_record
from dev_org.service import settings
from dev_org.service.journal.sinks import catch_up
from dev_org.service.journal.sinks import records as _sinks

if TYPE_CHECKING:
    from collections.abc import Callable


def loop_event_sink(
    durable: Callable[[dict[str, object]], None] | None = None,
) -> Callable[[str, dict[str, object]], None]:
    """An audit sink for BoardLoop events: append each to the durable log.

    Loop choices and results are events (A28); appending them to the durable
    store (the authoritative sink) and the same ``follow.jsonl`` trace that
    ``dev-org follow`` reads keeps the loop's work observable with the
    deliveries (t-GH-619). ``durable`` is an optional already-built durable
    appender; when omitted the sink builds the one that also adds the events
    the store missed while it was down (DEL-R29, issue #5620). The sink is
    best-effort: a trace or durable write failure never fails the loop.
    """
    trace = settings.CONFIG_DIR / "follow.jsonl"
    durable = catch_up.loop_store_sink(trace) if durable is None else durable
    log = _sinks.log_store_writer()

    def sink(event_type: str, payload: dict[str, object]) -> None:
        # The same task id the delivery runner builds (t-GH-<number>), so the
        # loop's events merge with the engine's into one work-view row instead
        # of a duplicate (#94 vs t-GH-94).
        number = str(payload.get("external_id") or "")
        task_id = f"t-GH-{number}" if number else ""
        record: dict[str, object] = {
            "event_type": event_type,
            "task_id": task_id,
            "title": str(payload.get("title") or ""),
            "source": "dev-org-loop",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": payload,
        }
        if payload.get("attempt_id"):  # an attempt's own event, such as its quiet, joins its history
            record["attempt_id"] = str(payload["attempt_id"])
        try:
            append_record(trace, record)
        except OSError:
            return
        # The same event reaches the log store `dev-org log` reads, so the log
        # page shows the loop's live work (t-GH-726); best-effort.
        log(record)
        try:
            durable(record)
        except Exception:  # noqa: BLE001 - a durable-log write never fails the loop
            return

    return sink
