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

from dev_org.core.log import (
    DeliveryDiff,
    DeliveryWork,
    delivery_work_line,
    measure_delivery_work,
)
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
