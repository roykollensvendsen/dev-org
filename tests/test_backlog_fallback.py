"""Tests for picking from the stored tasks when GitHub is down (issue #4301)."""

from __future__ import annotations

import functools
import json
import subprocess
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.gateway.board_read import reads
from dev_org.core.board.issues.backlog_graph.graph import BacklogGraph
from dev_org.core.board.store.backlog_fallback import FALLBACK, MAX_STORED_AGE_S, stored_candidates
from dev_org.foundation.state.models import BacklogTask
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.service.board import stored_board_wiring
from dev_org.service.hosts import board_wiring, hub_store

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _graph() -> BacklogGraph:
    first = BacklogTask(id="a", title="first", author="roy")
    second = BacklogTask(id="b", title="second", author="roy", dependencies=["a"])
    done = BacklogTask(id="c", title="done", author="roy", status="closed")
    return BacklogGraph.of([second, done, first])


Events = list[tuple[str, dict[str, object]]]


def _run(read: Callable[[], tuple[BacklogGraph, float]]) -> tuple[list[tuple[str, BacklogTask]], Events]:
    """The candidates of one fallback over ``read``, and the events it wrote."""
    events: Events = []
    got = stored_candidates(read, "gh down", lambda kind, data: events.append((kind, data)))
    return got, events


def _good_runner() -> Callable[..., subprocess.CompletedProcess[str]]:
    """A gh runner whose board answers one open issue and no pull requests."""
    answers = {"issue": '[{"number": 4, "title": "Four", "labels": [], "body": ""}]', "pr": "[]"}

    def run(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 0, answers[command[1]], "")

    return run


def _failing_runner(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
    """A gh runner whose board read fails, as it does when GitHub is down."""
    return subprocess.CompletedProcess(command, 1, "", "cannot read the board")


def _store_with_tasks(at: datetime) -> InMemoryStore:
    """A store holding issue 7, which waits on the open issue 5."""
    store = InMemoryStore()
    five = BacklogTask(id="t-GH-5", title="Five", author="roy", tracker_numbers={"github": 5})
    seven = BacklogTask(
        id="t-GH-7", title="Seven", author="roy", dependencies=["t-GH-5"], tracker_numbers={"github": 7}
    )
    store.save_backlog_task(seven, by="roy", at=at)
    store.save_backlog_task(five, by="roy", at=at)
    return store


def _fallback_records(config_dir: Path) -> list[dict[str, object]]:
    """The payloads of the ``backlog.fallback`` records in the follow trace."""
    path = config_dir / "follow.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    records = [json.loads(line) for line in lines if line.strip()]
    return [record["payload"] for record in records if record["event_type"] == FALLBACK]


@pytest.fixture
def folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Throwaway state and config folders; returns the config folder."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path / "config"))
    return tmp_path / "config"


def _github(monkeypatch: pytest.MonkeyPatch, runner: Callable[..., subprocess.CompletedProcess[str]]) -> None:
    """Let the loop's board read run the real gateway read against this gh runner."""
    monkeypatch.setattr(
        board_wiring, "fetch_open_issues", functools.partial(reads.fetch_open_issues, run=runner)
    )


def test_failed_read_picks_stored_open_tasks_in_order() -> None:
    got, events = _run(lambda: (_graph(), 60.0))
    assert [task_id for task_id, _ in got] == ["a", "b"]
    assert events == [(FALLBACK, {"error": "gh down", "age_s": 60.0, "used": True})]


def test_stale_empty_or_unreachable_store_gives_none() -> None:
    stale, stale_events = _run(lambda: (_graph(), MAX_STORED_AGE_S + 1.0))
    empty, empty_events = _run(lambda: (BacklogGraph.of([]), 1.0))

    def broken() -> tuple[BacklogGraph, float]:
        message = "no store"
        raise OSError(message)

    gone, gone_events = _run(broken)
    assert stale == empty == gone == []
    assert [e[1]["used"] for e in stale_events + empty_events + gone_events] == [False, False, False]


def test_the_loop_read_picks_stored_tasks_when_github_is_down(
    folders: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store_with_tasks(datetime.now(UTC) - timedelta(minutes=5))
    monkeypatch.setattr(hub_store, "open_hub_store", lambda **_: store)
    _github(monkeypatch, _failing_runner)

    issues = stored_board_wiring.fetch_open_issues("o/r")

    assert [issue.external_id for issue in issues] == ["5", "7"]
    assert issues[1].dependencies == {"5": "open"}
    (record,) = _fallback_records(folders)
    assert record["used"] is True
    assert "cannot read the board" in str(record["error"])
    assert 0 < float(str(record["age_s"])) < MAX_STORED_AGE_S


def test_the_loop_read_waits_when_the_stored_copy_is_stale(
    folders: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store_with_tasks(datetime.now(UTC) - timedelta(seconds=MAX_STORED_AGE_S + 60))
    monkeypatch.setattr(hub_store, "open_hub_store", lambda **_: store)
    _github(monkeypatch, _failing_runner)

    with pytest.raises(DeliveryError):
        stored_board_wiring.fetch_open_issues("o/r")

    (record,) = _fallback_records(folders)
    assert record["used"] is False
    assert "too old" in str(record["why"])


def test_the_loop_read_waits_when_the_store_is_unreachable(
    folders: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hub_store, "open_hub_store", lambda **_: None)
    _github(monkeypatch, _failing_runner)

    with pytest.raises(DeliveryError):
        stored_board_wiring.fetch_open_issues("o/r")

    (record,) = _fallback_records(folders)
    assert record["used"] is False


def test_github_answering_never_asks_the_store(folders: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def must_not_open(**_: object) -> None:
        pytest.fail("the store was opened although GitHub answered")

    monkeypatch.setattr(hub_store, "open_hub_store", must_not_open)
    _github(monkeypatch, _good_runner())

    with_fallback = stored_board_wiring.fetch_open_issues("o/r")
    without = reads.fetch_open_issues("o/r", run=_good_runner())

    assert with_fallback == without
    assert [issue.external_id for issue in with_fallback] == ["4"]
    assert _fallback_records(folders) == []
