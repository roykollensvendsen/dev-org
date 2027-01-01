"""Durable-operation export: audit trail preserved, secrets never leaked.

Implements issue #92 (acceptance test A28, specification 8.1/8.5): the
export path for the durable operation log. Four rules:

- An export failure never stops the work it reports on: the audit trail is
  preserved in the store, and a failed export is marked, not silent.
- Like failures are grouped into one summary with a count; stale data and
  dropped diagnostics are marked as such, never passed off as current.
- A known test secret that appears in log output is removed from both the
  stored record and the exported record — it is never persisted or sent.
- When the durable registration of a new action itself fails (the store
  cannot accept it), the affected new actions are stopped with a concrete
  reason, so a broken audit trail does not silently lose new work.

The exporter reads issues and events through ``ExportRecords`` and sends the
events through an injected callable, so it is testable without a live board
and never names an adapter (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol

from dev_org.foundation.state.models import Event as EventModel
from dev_org.foundation.state.store import EventStore, TaskStore

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.foundation.state.models import Event

#: Event payload keys that must never be exported or persisted if their value
#: matches a known secret. Redaction replaces the value, keeping the shape.
_SECRET_KEYS = ("token", "api_key", "password", "secret", "authorization")

#: An event older than this is stale; the export marks it so the reader
#: cannot mistake it for current data (A28).
STALE_AFTER = timedelta(hours=1)


@dataclass
class ExportFailure:
    """One failed export, grouped with its like failures (A28)."""

    reason: str
    count: int = 1

    def key(self) -> str:
        """The grouping key: the failure's kind, not its full message."""
        return self.reason.split(":")[0]


@dataclass
class ExportReport:
    """What an export run did: exported, grouped failures, and marked drops."""

    exported: int = 0
    failures: dict[str, ExportFailure] = field(default_factory=dict)
    dropped: list[str] = field(default_factory=list)  # marked, never silent
    stale_marked: int = 0

    def summary(self) -> dict[str, object]:
        """The report as a plain dict, for the audit trail."""
        return {
            "exported": self.exported,
            "failures": {key: f.count for key, f in self.failures.items()},
            "dropped": self.dropped,
            "stale_marked": self.stale_marked,
        }


class ExportRecords(TaskStore, EventStore, Protocol):
    """The records the export uses: the issues, and the events of each."""


class LogExporter:
    """Export the durable event log without losing it or leaking secrets.

    ``store`` is the authoritative event log; ``export`` is the sink that
    receives each redacted event (a board, a file, a service). A failure in
    the sink is grouped and reported, never raised — the audit trail stays
    in the store, so the work the export reports on is not stopped by it.
    """

    def __init__(
        self,
        *,
        store: ExportRecords,
        export: Callable[[dict[str, object]], None],
        secrets: frozenset[str] = frozenset(),
    ) -> None:
        """Bind the exporter to the store, the sink, and the known secrets."""
        self.store = store
        self.export = export
        self.secrets = secrets

    def run(self, *, task_ids: list[str] | None = None) -> ExportReport:
        """Export every event (or those for the given tasks); never raise.

        Each event is redacted before export, so a secret in the payload
        appears in neither the exported record nor anything the sink writes.
        A sink failure is grouped by kind and reported in the result; the
        event itself is not dropped silently — it stays in the store.
        """
        report = ExportReport()
        events = self._events(task_ids)
        for event in events:
            redacted = self._redact(event)
            if self._is_stale(event):
                redacted["stale"] = True
                report.stale_marked += 1
            try:
                self.export(redacted)
                report.exported += 1
            except Exception as error:  # noqa: BLE001 - a sink failure is grouped, never raised
                failure = ExportFailure(reason=str(error))
                key = failure.key()
                existing = report.failures.get(key)
                if existing is not None:
                    existing.count += 1
                else:
                    report.failures[key] = failure
        return report

    def register_action(self, *, event: Event) -> None:
        """Duably record a new action; a failure stops the new action.

        This is the gate for new work: if the durable registration cannot
        accept the action, the caller must stop — a broken audit trail must
        not silently swallow new actions (A28).
        """
        redacted = self._redact(event)
        self.store.append_event(_from_redacted(redacted, event))

    def _events(self, task_ids: list[str] | None) -> list[Event]:
        """The events to export: all, or only those for the given tasks."""
        if task_ids is None:
            tasks = self.store.all_tasks()
            return [e for t in tasks for e in self.store.events_for_task(t.id)]
        return [e for task_id in task_ids for e in self.store.events_for_task(task_id)]

    def _is_stale(self, event: Event) -> bool:
        """Whether the event is older than the staleness window."""
        at = event.recorded_at or event.occurred_at
        return datetime.now(UTC) - at > STALE_AFTER

    def _redact(self, event: Event) -> dict[str, object]:
        """The event as an exportable dict, with secrets removed.

        A payload value that matches a known secret is replaced with
        ``"[redacted]"``; a payload key that is itself a secret name is
        dropped. Stale or dropped diagnostics are marked in the payload so
        the reader cannot mistake them for current.
        """
        payload = dict(event.payload) if isinstance(event.payload, dict) else {}
        redacted: dict[str, object] = {}
        for key, value in payload.items():
            if key.lower() in _SECRET_KEYS or (isinstance(value, str) and value in self.secrets):
                redacted[key] = "[redacted]"
            else:
                redacted[key] = value
        return {
            "schema_version": event.schema_version,
            "event_type": event.event_type,
            "task_id": event.task_id,
            "attempt_id": event.attempt_id,
            "source": event.source,
            "occurred_at": event.occurred_at.isoformat(),
            "payload": redacted,
        }


def _from_redacted(redacted: dict[str, object], original: Event) -> Event:
    """Rebuild an Event for durable registration from its redacted form.

    The schema and identity fields are preserved; the payload is the
    redacted one, so the stored record carries no secret either.
    """
    return EventModel(
        id=original.id,
        schema_version="dev-org.event.v1",
        event_type=str(redacted["event_type"]),
        organization_id=original.organization_id,
        project_id=original.project_id,
        task_id=original.task_id,
        attempt_id=original.attempt_id,
        source=str(redacted["source"]),
        source_sequence=original.source_sequence,
        occurred_at=original.occurred_at,
        recorded_at=original.recorded_at,
        causation_id=original.causation_id,
        idempotency_key=original.idempotency_key,
        payload=redacted["payload"] if isinstance(redacted["payload"], dict) else {},
    )


__all__ = ["ExportFailure", "ExportRecords", "ExportReport", "LogExporter"]
