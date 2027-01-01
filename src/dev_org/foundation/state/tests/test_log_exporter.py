"""The durable event log and what feeds it continuously (t-GH-619, issue #90).

These unit tests need no database: they hold a fake durable store in memory and
prove the delivery path — the loop, the delivery runner, and the recorded
session start — appends each event to it, so a fresh ``follow`` reads the
event from the durable without a ``reconstruct``. On the old code the wires
that fed the durable were missing, so a delivery's own events reached only the
recovery trace and the durable stayed empty (a stale view) until a manual
reconstruct; these are the red-before / green-after tests.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from dev_org import cli
from dev_org.core.observe.log.log import (
    DeliveryDiff,
    DeliveryWork,
    delivery_work_line,
    measure_delivery_work,
)
from dev_org.foundation.state.log_exporter import LogExporter
from dev_org.foundation.state.models import Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.state.trace_event import event_from_trace
from dev_org.service import settings
from dev_org.service.journal.follow import watch as follow_watch
from dev_org.service.journal.sinks import records as sinks_records
from dev_org.service.loop import loop_events, tmux_view


class _FakeDurable:
    """A stand-in for the durable event store, holding Events in memory.

    It mirrors the two store faces a delivery uses: a write side (called by the
    best-effort durable sink when an observation record reaches it) and a read
    side (the faithful shape ``follow`` reads back). Keeping both in one object
    is what lets a test prove that what a delivery writes is what a fresh
    follow reads — the continuity property of t-GH-619, without a database.
    """

    def __init__(self) -> None:
        self.events: list[Event] = []

    def write(self, record: dict[str, object]) -> None:
        """Append one trace-shaped record as an Event, like the durable sink."""
        task_id = str(record.get("task_id") or "")
        attempt_id = str(record.get("attempt_id") or "")
        self.events.append(event_from_trace(record, task_id=task_id, attempt_id=attempt_id))

    def read_follow_batch(self, _cursor: int | None) -> tuple[list[Event], int, bool]:
        """The whole log as ``follow`` sees it: events, new high-water, fresh."""
        return list(self.events), len(self.events), True


def _delivery_record(event_type: str = "attempt.preserved") -> dict[str, object]:
    """A trace-shaped record a delivery writes: the runner's own event."""
    return {
        "event_type": event_type,
        "task_id": "t-GH-77",
        "attempt_id": "a-t-GH-77-run1",
        "organization_id": "o-1",
        "project_id": "p-1",
        "source": "dev-org",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"branch": "devorg/77-slug", "reason": "aborted mid-run"},
    }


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


def test_a_delivery_tracks_its_distinct_commits_and_its_pr_diff() -> None:
    """Two commits and a +X/-Y diff on the delivered PR read back exactly (t-GH-501)."""
    work = DeliveryWork(
        commits=2,
        diff=DeliveryDiff(files=5, additions=120, deletions=30),
    )
    # The loop records the same shape it reads back: the payload dict.
    recorded = work.to_dict()
    assert recorded == {
        "commits": 2,
        "diff": {"files": 5, "additions": 120, "deletions": 30},
    }
    assert DeliveryWork.from_dict(recorded) == work
    # The operator sees "2 commits, 5 files, +120/-30", so a two-commit
    # delivery is told apart from the ~100 poll rows that also advanced timestamps.
    assert delivery_work_line(work) == "2 commits, 5 files, +120/-30"


def test_a_one_commit_delivery_reports_one_commit() -> None:
    """A delivery with a single commit reads as one commit, not a count or none."""
    work = DeliveryWork(commits=1, diff=DeliveryDiff(files=2, additions=9, deletions=1))
    assert delivery_work_line(work) == "1 commit, 2 files, +9/-1"


def test_a_poll_that_only_advances_timestamps_is_not_work() -> None:
    """A delivery with no measured commits/diff reads as unknown work, never zero.

    The measure is per-PR (distinct commits and diff from the gateway), so a
    poll that only advanced a timestamp contributes nothing: an unmeasured or
    empty work renders ``work unknown``, not a fabricated ``0 commits``
    (t-GH-501, the 10094-rows-vs-two-commits phenomenon).
    """
    assert delivery_work_line(None) == "work unknown"
    assert delivery_work_line(DeliveryWork()) == "work unknown"
    assert delivery_work_line(DeliveryWork(commits=2)) == "2 commits"


def test_the_gateway_reading_never_fails_the_delivery() -> None:
    """A reader that raises yields unknown work; the best-effort measure never raises.

    The ``#501`` measurement pattern: an unreachable gateway, a missing PR, or
    a malformed reply must not fail, delay, or guess for a delivery. The
    measure returns an all-unknown work instead, which the loop records as a
    delivered event without a measured work figure.
    """

    def exploding(_: object) -> DeliveryWork:
        message = "gateway: connection refused"
        raise RuntimeError(message)

    work = measure_delivery_work(exploding, "issue")
    assert work == DeliveryWork(commits=None, diff=None)
    assert delivery_work_line(work) == "work unknown"


def test_a_partial_gateway_reply_is_partial_not_a_guess() -> None:
    """Parts the gateway did not report stay unknown, never filled with a zero."""

    def partial(_: object) -> DeliveryWork:
        return DeliveryWork(commits=None, diff=DeliveryDiff(files=1, additions=None, deletions=None))

    work = measure_delivery_work(partial, "issue")
    assert work.commits is None
    assert work.diff is not None
    assert work.diff.files == 1
    assert work.diff.additions is None  # unknown, never 0
    assert delivery_work_line(work) == "1 file"


def test_the_delivery_runner_feeds_the_durable_without_reconstruct(tmp_path, monkeypatch, capsys) -> None:
    """A delivery's own events reach the durable store, so follow reads them.

    Continuity (t-GH-619 acceptance): after ``_delivery_event_sink`` writes a
    delivery event, a fresh follow reads it from the durable with no
    ``reconstruct`` call. Red on the old code — the sink wrote only the recovery
    trace, the durable stayed empty.
    """
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(follow_watch, "CONFIG_DIR", tmp_path)
    durable = _FakeDurable()
    monkeypatch.setattr(sinks_records, "durable_event_sink", lambda: durable.write)
    monkeypatch.setattr(follow_watch, "_durable_follow_batch", staticmethod(durable.read_follow_batch))
    cursor_path = follow_watch._follow_cursor_path("reader-a")  # noqa: SLF001 - direct helper test

    sinks_records.delivery_event_sink(trace=cli.CONFIG_DIR / "follow.jsonl")(_delivery_record())

    had, _identity = follow_watch._follow_once(cursor_path)  # noqa: SLF001 - a fresh follow, no reconstruct
    assert had is True  # the durable event was shown
    out = capsys.readouterr().out
    assert "attempt.preserved" in out
    assert "t-GH-77" in out


def test_the_loop_audit_sink_feeds_the_durable_store(tmp_path, monkeypatch) -> None:
    """A loop pick appends to the durable store, not only the trace.

    The BoardLoop's audit sink writes loop choices/results. It must feed the
    authoritative durable store too, so ``follow`` observes the loop without a
    ``reconstruct`` (t-GH-619).
    """
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(follow_watch, "CONFIG_DIR", tmp_path)
    durable = _FakeDurable()
    monkeypatch.setattr(loop_events.catch_up, "loop_store_sink", lambda _trace: durable.write)

    sink = loop_events.loop_event_sink()
    sink("loop.picked", {"external_id": "94", "title": "Tool registry"})

    assert any(e.event_type == "loop.picked" and e.task_id == "t-GH-94" for e in durable.events)
    # The recovery trace still holds the same record (the trace is the recovery copy).
    trace = tmp_path / "follow.jsonl"
    assert "loop.picked" in trace.read_text(encoding="utf-8")


def test_a_recorded_session_start_feeds_the_durable_store(tmp_path, monkeypatch) -> None:
    """A delivery's recorded start reaches the durable store (t-GH-619).

    The session-start record drives reconciliation and the work view; it must
    also land in the durable store so a fresh follow reads it from the durable
    rather than waiting for a reconstruct.
    """
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(follow_watch, "CONFIG_DIR", tmp_path)
    durable = _FakeDurable()
    monkeypatch.setattr(sinks_records, "durable_event_sink", lambda: durable.write)

    tmux_view.record_session_start(
        {
            "task_id": "t-GH-7",
            "attempt_id": "a-t-GH-7-run1",
            "external_id": "7",
            "engine": "opencode",
            "model": "acme/m1",
            "node": "local",
        }
    )

    assert any(e.event_type == "session.started" and e.task_id == "t-GH-7" for e in durable.events)


def test_follow_shows_the_recovery_trace_when_the_durable_is_empty(tmp_path, monkeypatch, capsys) -> None:
    """A reachable-but-empty durable falls back to the recovery trace, truthfully.

    The #614 degradation banner (t-GH-619 acceptance): when the durable store
    holds nothing while the recovery trace has events, ``follow`` says the store
    is behind and shows the recovery trace in the interim, never a silently
    empty (stale) timeline.
    """
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(follow_watch, "CONFIG_DIR", tmp_path)
    trace = tmp_path / "follow.jsonl"
    trace.write_text(
        json.dumps(_delivery_record()) + "\n",  # the recovery copy has a live event
        encoding="utf-8",
    )
    monkeypatch.setattr(
        follow_watch,
        "_durable_follow_batch",
        staticmethod(lambda _c: ([], 0, True)),  # durable empty
    )
    cursor_path = follow_watch._follow_cursor_path("reader-a")  # noqa: SLF001 - direct helper test

    _had, _identity = follow_watch._follow_once(cursor_path)  # noqa: SLF001
    out = capsys.readouterr().out
    assert "empty or behind the trace" in out  # the degradation banner
    assert "recovery trace" in out
    assert "t-GH-77" in out  # the recovery trace is shown in the interim
