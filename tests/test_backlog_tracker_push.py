"""dev-org keeps a task change in its own store before GitHub hears of it (issue #4397)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from dev_org.backlog import tracker_push
from dev_org.loop_wiring import merge_pass, task_push

if TYPE_CHECKING:
    from pathlib import Path


class FakeTracker:
    """A tracker that holds tasks in memory and can be told to fail its next writes."""

    def __init__(self) -> None:
        self.tasks: dict[int, dict[str, Any]] = {7: {"state": "open", "labels": ["ready"], "depends_on": []}}
        self.failures = 0

    def read_task(self, number: int) -> dict[str, Any]:
        return dict(self.tasks[number])

    def write_task(self, number: int, fields: dict[str, Any]) -> None:
        if self.failures:
            self.failures -= 1
            msg = "GitHub is down"
            raise RuntimeError(msg)
        self.tasks[number] = {**self.tasks[number], **fields}


class Trace:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []

    def __call__(self, kind: str, facts: dict[str, object]) -> None:
        self.events.append((kind, facts))


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    return tmp_path / tracker_push.STORE_NAME


CHANGE = {"state": "closed", "labels": ["done", "agent"], "depends_on": [3]}


def test_change_survives_a_failed_tracker_call(store: Path) -> None:
    tracker, trace = FakeTracker(), Trace()
    tracker.failures = 1
    assert not tracker_push.change_task(7, CHANGE, tracker, trace)
    [kept] = tracker_push.load(store)
    assert kept["fields"] == {"state": "closed", "labels": ["agent", "done"], "depends_on": [3]}
    assert kept["pushed"] is False
    assert tracker.tasks[7]["state"] == "open"
    assert trace.events[0][0] == "task_push_failed"


def test_failed_push_is_retried_until_the_tracker_shows_it(store: Path) -> None:
    tracker, trace = FakeTracker(), Trace()
    tracker.failures = 2
    tracker_push.change_task(7, CHANGE, tracker, trace)
    assert tracker_push.push_pending(tracker, trace) == 1
    assert tracker_push.push_pending(tracker, trace) == 0
    assert [kind for kind, _ in trace.events] == ["task_push_failed", "task_push_failed", "task_pushed"]
    assert [facts["try"] for _, facts in trace.events] == [1, 2, 3]
    assert tracker_push.push_pending(tracker, trace) == 0
    assert len(trace.events) == 3
    assert tracker_push.load(store)[0]["pushed"] is True


def test_tracker_ends_up_holding_the_stored_state(store: Path) -> None:
    tracker, trace = FakeTracker(), Trace()
    tracker.failures = 1
    tracker_push.change_task(7, CHANGE, tracker, trace)
    tracker_push.push_pending(tracker, trace)
    stored = tracker_push.load(store)[0]["fields"]
    assert tracker_push.shows(tracker, 7, stored)
    assert tracker.read_task(7)["state"] == "closed"


def test_a_tracker_that_does_not_show_the_write_stays_pending(store: Path) -> None:
    tracker, trace = FakeTracker(), Trace()
    tracker.write_task = lambda _number, _fields: None  # type: ignore[method-assign]
    assert not tracker_push.change_task(7, CHANGE, tracker, trace)
    assert trace.events[0][0] == "task_push_unseen"
    assert tracker_push.load(store)[0]["pushed"] is False


def test_the_loops_look_retries_a_pending_change(store: Path) -> None:
    tracker, trace = FakeTracker(), Trace()
    tracker.failures = 1
    tracker_push.change_task(7, CHANGE, tracker, trace)
    assert task_push.look(tracker, trace) == "task changes: all shown on the tracker"
    assert sorted(tracker.read_task(7)["labels"]) == ["agent", "done"]
    assert store.exists()


@pytest.mark.usefixtures("store")
def test_the_loops_look_says_when_no_tracker_can_be_reached() -> None:
    assert task_push.look(None, Trace()) == "task changes: not pushed, no tracker can be reached"


def test_the_merge_pass_retries_pending_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    monkeypatch.setattr(task_push, "look", lambda tracker, _record: seen.append(type(tracker).__name__) or "")
    merge_pass.push_task_changes(object(), lambda _kind, _facts: None)
    assert seen == ["GitHubTracker"]


def test_github_tracker_maps_state_and_labels() -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    class Adapter:
        def read_issue(self, external_id: str) -> dict[str, object]:
            return {"external_id": external_id, "state": "closed", "labels": ["b", "a"], "body": "x"}

        def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
            calls.append((external_id, fields))

    tracker = task_push.GitHubTracker(Adapter())
    tracker.write_task(7, {"state": "closed", "labels": ["a", "b"], "depends_on": [3]})
    assert calls == [("7", {"state": "closed", "labels": ["a", "b"]})]
    assert tracker.read_task(7)["labels"] == ["b", "a"]
