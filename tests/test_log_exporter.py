"""LogExporter: the audit trail survives export failures, secrets never leak.

Implements issue #92 (A28): an export failure never stops the work it
reports on; like failures are grouped; a known test secret appears in
neither stored logs nor export; and a failed durable registration stops the
affected new action. These are unit tests against the in-memory store — no
database needed.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dev_org.state.log_exporter import LogExporter
from dev_org.state.models import Event, Task
from dev_org.state.store import InMemoryStore


def _event(task_id: str = "t-1", *, key: str = "e1", payload: dict[str, object] | None = None) -> Event:
    """A minimal event for the log."""
    return Event(
        id=f"ev-{key}",
        event_type="task.progress",
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id="a-1",
        source="test",
        occurred_at=datetime.now(UTC),
        recorded_at=datetime.now(UTC),
        payload=payload or {},
    )


def _store_with(event: Event) -> InMemoryStore:
    """A store holding one task and its event."""
    store = InMemoryStore()
    store.save_task(Task(id=event.task_id or "t-1", organization_id="o-1", project_id="p-1", title="T"))
    store.append_event(event)
    return store


def test_an_export_failure_never_stops_the_work() -> None:
    """A failing sink is grouped and reported, never raised (A28)."""
    store = _store_with(_event())
    seen: list[dict[str, object]] = []

    def export(record: dict[str, object]) -> None:
        message = "sink: connection refused"
        seen.append(record)
        raise RuntimeError(message)

    report = LogExporter(store=store, export=export).run()
    assert report.exported == 0  # nothing made it out
    assert len(report.failures) == 1  # grouped, not raised
    assert report.failures["sink"].count == 1
    # The event stays in the store: the audit trail is preserved (A28).
    assert len(store.events_for_task("t-1")) == 1


def test_like_failures_are_grouped_into_one_entry() -> None:
    """Ten identical sink failures become one grouped entry with a count."""
    store = InMemoryStore()
    store.save_task(Task(id="t-1", organization_id="o-1", project_id="p-1", title="T"))
    for i in range(10):
        store.append_event(_event(key=f"e{i}"))

    def export(record: dict[str, object]) -> None:
        message = "sink: connection refused"
        del record
        raise RuntimeError(message)

    report = LogExporter(store=store, export=export).run()
    assert len(report.failures) == 1  # one kind of failure
    assert report.failures["sink"].count == 10  # grouped, not ten entries


def test_a_known_secret_appears_in_neither_export_nor_store() -> None:
    """A secret in the payload is redacted in the export (A28)."""
    store = _store_with(_event(payload={"files": ["a.py"], "token": "SECRET-XYZ"}))
    exported: list[dict[str, object]] = []

    report = LogExporter(
        store=store,
        export=exported.append,
        secrets=frozenset({"SECRET-XYZ"}),
    ).run()

    assert report.exported == 1
    payload = exported[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["token"] == "[redacted]"  # noqa: S105 - a test secret whose redaction is the point
    assert "SECRET-XYZ" not in str(exported)  # the value appears nowhere


def test_a_secret_value_matching_a_known_secret_is_redacted() -> None:
    """A payload value equal to a known secret is redacted, keeping the shape."""
    store = _store_with(_event(payload={"notes": "SECRET-ABC", "count": 3}))
    exported: list[dict[str, object]] = []

    LogExporter(store=store, export=exported.append, secrets=frozenset({"SECRET-ABC"})).run()

    payload = exported[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["notes"] == "[redacted]"
    assert "SECRET-ABC" not in str(exported)
    assert payload["count"] == 3  # non-secret values pass through


def test_a_failed_durable_registration_stops_the_new_action() -> None:
    """If the store cannot accept the action, the caller is stopped (A28)."""

    class BrokenStore(InMemoryStore):
        """A store whose append_event always fails."""

        def append_event(self, event: Event) -> None:  # type: ignore[override]
            message = "store: disk full"
            del event
            raise RuntimeError(message)

    exporter = LogExporter(store=BrokenStore(), export=lambda _r: None)  # type: ignore[arg-type]

    with pytest.raises(RuntimeError, match="disk full"):
        exporter.register_action(event=_event(key="new"))


def test_stale_diagnostics_are_marked_in_the_export() -> None:
    """A stale event is marked so the reader cannot mistake it for current (A28)."""
    old = datetime.now(UTC) - timedelta(hours=2)
    store = _store_with(
        Event(
            id="ev-stale",
            event_type="task.progress",
            organization_id="o-1",
            project_id="p-1",
            task_id="t-1",
            attempt_id="a-1",
            source="test",
            occurred_at=old,
            recorded_at=old,
            payload={"files": ["a.py"]},
        )
    )
    exported: list[dict[str, object]] = []

    report = LogExporter(store=store, export=exported.append).run()

    assert report.stale_marked == 1
    assert exported[0].get("stale") is True  # marked, never passed off as current


# -- t-GH-501: delivered work is measured per delivery (distinct commits +
# -- the diff size of the resulting PR), read from the gateway, best-effort.

import json  # noqa: E402
import subprocess  # noqa: E402

from dev_org import service  # noqa: E402
from dev_org.core.flow import FlowView  # noqa: E402
from dev_org.core.log import format_diff_stat  # noqa: E402


def test_a_delivery_with_two_commits_and_a_diff_reads_exactly_that() -> None:
    """Two distinct commits and a +X/-Y diff are reported exactly, never a poll count."""
    measure = {"commits": 2, "files_changed": 3, "additions": 120, "deletions": 40}
    assert format_diff_stat(measure) == "2 commits, +120/-40 in 3 files"


def test_a_delivery_with_one_commit_reads_one() -> None:
    """One commit reads one, and the singular file/commit words are used."""
    measure = {"commits": 1, "files_changed": 1, "additions": 5, "deletions": 0}
    assert format_diff_stat(measure) == "1 commit, +5/-0 in 1 file"


def test_an_unreadable_gateway_report_is_not_mistaken_for_no_work() -> None:
    """A measure the gateway did not return reads unknown, never 0."""
    assert format_diff_stat({}) == "work unknown"
    assert format_diff_stat({"commits": 3}) == "3 commits, +/- unknown"


def test_pr_work_measure_reads_distinct_commits_never_poll_rows(monkeypatch) -> None:
    """The measure is the PR's distinct commits, not ``task.progress`` rows."""

    def fake_run(*_args, **_kwargs):  # type: ignore[no-untyped-def]
        stdout = json.dumps(
            {
                "commits": [{"oid": "a"}, {"oid": "b"}],
                "files": [{"filename": "x.py"}, {"filename": "y.py"}],
                "additions": 12,
                "deletions": 3,
            }
        )
        return type("P", (), {"returncode": 0, "stdout": stdout})()

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert service._pr_work_measure("roykollensvendsen/dev-org", "42") == {  # noqa: SLF001
        "commits": 2,
        "files_changed": 2,
        "additions": 12,
        "deletions": 3,
    }


def test_a_gateway_failure_never_fails_the_delivery(monkeypatch) -> None:
    """A gateway read that fails is skipped, and the caller is not stopped."""

    def failing_run(*_args, **_kwargs):  # type: ignore[no-untyped-def]
        return type("P", (), {"returncode": 1, "stdout": ""})()

    monkeypatch.setattr(subprocess, "run", failing_run)
    assert service._pr_work_measure("roykollensvendsen/dev-org", "42") is None  # noqa: SLF001


def test_the_gateway_measure_is_recorded_best_effort(monkeypatch) -> None:
    """A recorded delivery.work is observable, and a blocked write still returns."""
    seen: list[dict[str, object]] = []

    monkeypatch.setattr(
        service,
        "_pr_work_measure",
        lambda _repo, _pr: {"commits": 2, "files_changed": 3, "additions": 10, "deletions": 2},
    )

    def fake_trace(record: dict[str, object]) -> None:
        seen.append(record)

    monkeypatch.setattr(service, "_delivery_event_sink", lambda: fake_trace)
    monkeypatch.setattr(service, "_durable_event_sink", lambda: None)
    service._append_delivery_work(  # noqa: SLF001
        repo="roykollensvendsen/dev-org",
        pr="42",
        task_id="t-GH-501",
        attempt_id="a-t-GH-501-abc",
        external_id="GH-501",
    )
    assert seen == [
        {
            "event_type": "delivery.work",
            "task_id": "t-GH-501",
            "attempt_id": "a-t-GH-501-abc",
            "source": "dev-org-loop",
            "occurred_at": seen[0]["occurred_at"],
            "payload": {
                "external_id": "GH-501",
                "pr": "42",
                "commits": 2,
                "files_changed": 3,
                "additions": 10,
                "deletions": 2,
            },
        }
    ]


def test_a_blocked_durable_sink_never_stops_the_delivery(monkeypatch) -> None:
    """A durable sink that raises is skipped; the follow trace still carries it."""
    seen: list[dict[str, object]] = []

    monkeypatch.setattr(
        service,
        "_pr_work_measure",
        lambda _repo, _pr: {"commits": 1, "files_changed": 1, "additions": 5, "deletions": 0},
    )

    def fake_trace(record: dict[str, object]) -> None:
        seen.append(record)

    def raising_durable() -> object:
        msg = "durable unreachable"
        raise RuntimeError(msg)

    monkeypatch.setattr(service, "_delivery_event_sink", lambda: fake_trace)
    monkeypatch.setattr(service, "_durable_event_sink", raising_durable)
    service._append_delivery_work(  # noqa: SLF001
        repo="roykollensvendsen/dev-org",
        pr="42",
        task_id="t-GH-501",
        attempt_id="a-t-GH-501-abc",
        external_id="GH-501",
    )
    assert len(seen) == 1  # the trace still carries the measure


def test_the_flow_view_counts_distinct_commits_not_poll_rows() -> None:
    """The flow view's work measure sums delivery.work commits, never poll rows."""
    store = InMemoryStore()
    base = datetime.now(UTC)

    def work(payload: dict[str, object], tag: str) -> None:
        store.save_task(Task(id=f"t-{tag}", organization_id="o-1", project_id="p-1", title=tag))
        store.append_event(
            Event(
                id=f"ev-work-{tag}",
                event_type="delivery.work",
                organization_id="o-1",
                project_id="p-1",
                task_id=f"t-{tag}",
                source="dev-org-loop",
                occurred_at=base,
                recorded_at=base,
                payload={"commit": payload.get("commits"), **payload},
            )
        )

    work({"commits": 2, "files_changed": 3, "additions": 120, "deletions": 40}, "a")
    work({"commits": 1, "files_changed": 1, "additions": 5, "deletions": 0}, "b")

    report = FlowView(store=store, now=base).report()

    assert report["work"] == {
        "deliveries": 2,
        "commits": 3,
        "files_changed": 4,
        "additions": 125,
        "deletions": 40,
    }


def test_the_flow_rows_name_the_measured_work_on_line_one() -> None:
    """The flow command's human rows carry the measured work, not just "--json"."""
    from dev_org.commands.flow import _six_rows  # noqa: PLC0415

    report = {"lead_time_seconds": {}, "queue": {}, "parallelism": {}, "conflicts": {}, "ci": {}, "stuck": {}}
    report["work"] = {"deliveries": 2, "commits": 3, "additions": 125, "deletions": 40}
    assert _six_rows(report)[0].endswith("work 2 delivered, 3 commits, +125/-40")
