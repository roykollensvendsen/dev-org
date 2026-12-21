"""What the follow views remember about a delivery, event by event (issue #2599)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dev_org.follow import steps, watch
from dev_org.state.models import Event

_KEY: tuple[str, str | None] = ("t-GH-1", "a-1")
_PICK: tuple[str, dict[str, object]] = ("loop.picked", {"lane": "a"})
_START: tuple[str, dict[str, object]] = ("session.started", {"node": "local", "model": "m1"})
_OPENED: tuple[str, dict[str, object]] = ("pr.opened", {"pr": 7})


def _events(*told: tuple[str, dict[str, object]]) -> list[Event]:
    return [
        Event(
            id=f"ev-{number}",
            event_type=kind,
            organization_id="o-1",
            project_id="p-1",
            task_id=_KEY[0],
            attempt_id=_KEY[1],
            source="test",
            payload=payload,
            occurred_at=datetime(2026, 12, 10, 9, 0, number, tzinfo=UTC),
        )
        for number, (kind, payload) in enumerate(told)
    ]


@pytest.mark.parametrize(
    ("told", "batch", "live"),
    [
        ([_PICK], {"lane": "a"}, {"lane": "a"}),
        # Only the live view remembers the model.
        ([_PICK, _START], {"lane": "a", "node": "local"}, {"lane": "a", "node": "local", "model": "m1"}),
        (
            [_PICK, _START, _OPENED],
            {"lane": "a", "node": "local", "pr": "7"},
            {"lane": "a", "node": "local", "model": "m1", "pr": "7"},
        ),
        # At an end the batch forgets the lane, and the live view forgets the delivery.
        ([_PICK, _START, _OPENED, ("loop.delivered", {"lane": "a"})], {"node": "local", "pr": "7"}, None),
        ([_PICK, _START, _OPENED, ("loop.failed", {})], {"node": "local", "pr": "7"}, None),
        # A value of the wrong type is not believed, and other events say nothing.
        ([_PICK, ("loop.picked", {"lane": 2}), ("pr.opened", {})], {"lane": "a"}, {"lane": "a"}),
        ([("task.progress", {"lane": "b"})], {}, {}),
        # A new pick after an end opens the lane again.
        (
            [_PICK, _START, ("loop.failed", {}), ("loop.picked", {"lane": "b"})],
            {"lane": "b", "node": "local"},
            {"lane": "b"},
        ),
    ],
)
def test_what_each_view_remembers_of_a_delivery(
    told: list[tuple[str, dict[str, object]]], batch: dict[str, str], live: dict[str, str] | None
) -> None:
    events = _events(*told)
    assert steps._follow_context(events) == {_KEY: batch}  # noqa: SLF001 - the memory under test
    state = watch._FollowWatchState()  # noqa: SLF001
    watch._merge_follow_context(state, events)  # noqa: SLF001
    assert state.lanes == ({} if live is None else {_KEY: live})


def test_a_batch_builds_on_an_earlier_refresh_without_changing_it() -> None:
    prior = {_KEY: {"lane": "a", "model": "m1"}}
    context = steps._follow_context(_events(_START, ("loop.delivered", {})), prior=prior)  # noqa: SLF001
    assert context == {_KEY: {"node": "local", "model": "m1"}}
    assert prior == {_KEY: {"lane": "a", "model": "m1"}}
