"""The sink every event of the board loop goes to (A28, t-GH-619).

The long-running loop, its merge pass and the one look of ``dev-org start
--once`` all append their events here. It came out of the loop's merge pass,
so a caller that only records an event does not take the merge pass along
(issue #4488). It imports neither the service nor the loop wiring.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import settings
from dev_org.sinks import records as _sinks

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
    appender; when omitted the sink builds its own best-effort one. The sink is
    best-effort: a trace or durable write failure never fails the loop.
    """
    trace = settings.CONFIG_DIR / "follow.jsonl"
    durable = _sinks.durable_event_sink() if durable is None else durable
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
        try:
            with trace.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
        except OSError:
            return
        # The same event reaches the log store `dev-org log` reads, so the log
        # page shows the loop's live work (t-GH-726); best-effort.
        log(record)
        if durable is not None:
            try:
                durable(record)
            except Exception:  # noqa: BLE001 - a durable-log write never fails the loop
                return

    return sink
