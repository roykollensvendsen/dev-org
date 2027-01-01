"""The loop fills the store with whole tasks from the open issues it read (issue #4439).

Step 2 of the own-backlog plan (epic #4283): the store holds whole tasks,
filled from GitHub at each look while GitHub still decides. The fill in
``dev_org.foundation.archive.backlog.fill`` turns the open issues into ``BacklogTask`` records
and saves each with its tracker number; ``loop_backlog_fill`` in the loop
wiring runs it at each look, best-effort, without ever stopping the look.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import _pg
import psycopg
import pytest

from dev_org.core.board.loop.board_loop.loop import BoardLoop
from dev_org.core.board.store.task_diff import DIFFED
from dev_org.entries.commands import work
from dev_org.foundation.archive.backlog.fill import AUTHOR, DEFAULT_PRIORITY, StoredIssue, fill, task_for
from dev_org.foundation.state import InMemoryStore, PostgresStore
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring import task_mirror

if TYPE_CHECKING:
    from dev_org.foundation.state.store import BacklogStore

DAY = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
NUMBER = 4439


def _issue(number: int = NUMBER, **overrides: Any) -> BoardIssue:
    fields: dict[str, Any] = {
        "external_id": str(number),
        "title": "Fill the store",
        "body": "The whole text.",
        "labels": frozenset({"prio:2", "type:delivery"}),
        "dependencies": {"1": "open", "2": "closed"},
    }
    fields.update(overrides)
    return BoardIssue(**fields)


def test_one_issue_becomes_a_whole_task_with_its_tracker_number() -> None:
    """A stored task carries title, text, priority, status, labels, dependencies and the GitHub number."""
    stored = StoredIssue(number=NUMBER, title="Fill", text="Body.", labels=("prio:2", "type:delivery"))
    task = task_for(stored)
    assert task.title == "Fill"
    assert task.text == "Body."
    assert task.priority == "P1"
    assert task.status == "open"
    assert task.labels == ["prio:2", "type:delivery"]
    assert task.tracker_numbers == {"github": NUMBER}
    assert task.id == "t-GH-4439"


def test_fill_saves_every_open_issue_the_loop_read() -> None:
    """After one look every open issue is a stored task."""
    store: BacklogStore = InMemoryStore()
    changes = fill(
        store,
        [StoredIssue(number=1, title="a"), StoredIssue(number=2, title="b")],
        at=DAY,
    )
    assert [t.id for t in store.all_backlog_tasks()] == ["t-GH-1", "t-GH-2"]
    assert len(changes) == 2


def test_filling_the_same_issues_twice_adds_no_task_and_no_change() -> None:
    """A second fill of unchanged issues keeps neither a task nor a change row."""
    store: BacklogStore = InMemoryStore()
    fill(store, [StoredIssue(number=1, title="a")], at=DAY)
    changes = fill(store, [StoredIssue(number=1, title="a")], at=DAY)
    assert len(store.all_backlog_tasks()) == 1
    assert changes == []
    assert len(store.backlog_changes()) == 1


def test_a_text_change_on_github_keeps_exactly_one_change_by_the_filler() -> None:
    """An issue whose text changed on GitHub adds one kept change naming the filler."""
    store: BacklogStore = InMemoryStore()
    fill(store, [StoredIssue(number=1, title="a", text="old")], at=DAY)
    changes = fill(store, [StoredIssue(number=1, title="a", text="new")], at=DAY + timedelta(minutes=1))
    assert len(changes) == 1
    assert changes[0].changed == {"text": "new"}
    assert changes[0].changed_by == AUTHOR
    assert changes[0].task_id == "t-GH-1"


def test_the_fill_defaults_to_the_lowest_priority_without_a_prio_label() -> None:
    """An issue with no ``prio:`` label is stored at the lowest priority."""
    assert task_for(StoredIssue(number=1, title="a")).priority == DEFAULT_PRIORITY


def test_two_priority_labels_give_the_lowest_priority_in_any_order() -> None:
    """Labels come in no order, so two priorities must not make the stored one change by chance."""
    one = task_for(StoredIssue(number=1, title="a", labels=("prio:1", "prio:2")))
    other = task_for(StoredIssue(number=1, title="a", labels=("prio:2", "prio:1")))
    assert one == other
    assert one.priority == DEFAULT_PRIORITY


def test_repeated_looks_add_nothing_and_a_changed_text_adds_one_change() -> None:
    """Through the loop's whole board step: same issue, no change; new text, one change by GitHub's filler."""
    store = InMemoryStore()
    keep = work.board_step(store, lambda _kind, _payload: None)  # type: ignore[arg-type]
    keep([_issue()])
    keep([_issue()])
    assert len(store.all_backlog_tasks()) == 1
    assert len(store.backlog_changes()) == 1
    keep([_issue(body="A new text.")])
    assert len(store.all_backlog_tasks()) == 1
    [_, change] = store.backlog_changes()
    assert change.changed == {"text": "A new text."}
    assert change.changed_by == AUTHOR


def test_loop_backlog_fill_saves_the_open_issues_of_a_look() -> None:
    """The loop's fill step keeps each open issue of a look as a whole task."""
    store: BacklogStore = InMemoryStore()
    events: list[tuple[str, dict[str, object]]] = []
    keep = task_mirror.loop_backlog_fill(store, lambda kind, payload: events.append((kind, payload)))
    keep([_issue(1), _issue(2)])
    assert [t.id for t in store.all_backlog_tasks()] == ["t-GH-1", "t-GH-2"]
    assert events == []


def test_a_look_stores_every_field_of_an_issue_and_a_second_look_adds_nothing() -> None:
    """Through the loop's step, a look keeps the whole issue; the same look again keeps no change."""
    store: BacklogStore = InMemoryStore()
    keep = task_mirror.loop_backlog_fill(store, lambda _kind, _payload: None)
    keep([_issue(external_id=f"GH-{NUMBER}")])
    keep([_issue(external_id=f"GH-{NUMBER}")])
    [task] = store.all_backlog_tasks()
    assert (task.id, task.title, task.text) == ("t-GH-4439", "Fill the store", "The whole text.")
    assert (task.priority, task.status) == ("P1", "open")
    assert task.labels == ["prio:2", "type:delivery"]
    assert sorted(task.dependencies) == ["t-GH-1", "t-GH-2"]
    assert task.tracker_numbers == {"github": NUMBER}
    assert len(store.backlog_changes()) == 1


def test_an_unreachable_store_is_written_to_the_trace_and_never_stops_the_look() -> None:
    """A store that cannot be reached writes a fill_failed event and the look goes on."""
    events: list[tuple[str, dict[str, object]]] = []
    keep = task_mirror.loop_backlog_fill(None, lambda kind, payload: events.append((kind, payload)))
    keep([_issue()])
    assert events == [("backlog.fill_failed", {"reason": "the backlog store is unreachable"})]


def test_a_failed_save_is_written_to_the_trace_and_never_stops_the_look() -> None:
    """A store that raises on save writes a fill_failed event and the look goes on."""
    events: list[tuple[str, dict[str, object]]] = []

    class Broken:
        def save_backlog_task(self, *_args: object, **_kwargs: object) -> None:
            message = "disk full"
            raise RuntimeError(message)

    keep = task_mirror.loop_backlog_fill(Broken(), lambda kind, payload: events.append((kind, payload)))  # type: ignore[arg-type]
    keep([_issue()])
    assert events == [("backlog.fill_failed", {"error": "disk full"})]


class _BrokenStore:
    """A store whose every save fails, as a lost disk would."""

    def save_backlog_task(self, *_args: object, **_kwargs: object) -> None:
        message = "disk full"
        raise OSError(message)


def _ready(number: str) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- src/{number}.py\n\n## Depends on\n\n- nothing\n"
    )
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=labels, body=body)


def _picked_with(store: object) -> tuple[str | None, list[str]]:
    """Run one real look of the board loop with the fill on ``store``; the pick and event kinds."""
    events: list[tuple[str, dict[str, object]]] = []
    delivered: list[str] = []

    def on_event(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    loop = BoardLoop(
        fetch=lambda: [_ready("7"), _ready("8")],
        deliver=lambda chosen: delivered.append(chosen.external_id),
        on_event=on_event,
        keep_board=task_mirror.loop_backlog_fill(store, on_event),  # type: ignore[arg-type]
    )
    chosen = loop.run_once()
    return (chosen.external_id if chosen else None), [kind for kind, _ in events]


def test_a_failing_store_never_changes_which_issue_the_loop_picks() -> None:
    """Through a real look, a missing or failing store picks the same issue a working one does."""
    working, working_events = _picked_with(InMemoryStore())
    missing, missing_events = _picked_with(None)
    broken, broken_events = _picked_with(_BrokenStore())
    assert working is not None
    assert working == missing == broken
    assert "backlog.fill_failed" not in working_events
    assert "backlog.fill_failed" in missing_events
    assert "backlog.fill_failed" in broken_events


class _LostDatabase:
    """A store whose database closed the connection, as a PostgreSQL crash does."""

    def save_backlog_task(self, *_args: object, **_kwargs: object) -> None:
        message = "the connection is closed"
        raise psycopg.OperationalError(message)

    load_dependency_graph = save_backlog_task


def _look_with(
    store: object, issues: list[BoardIssue]
) -> tuple[str | None, list[tuple[str, dict[str, object]]]]:
    """One real look with the whole board step the work command builds; the pick and the events."""
    events: list[tuple[str, dict[str, object]]] = []

    def on_event(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    loop = BoardLoop(
        fetch=lambda: issues,
        deliver=lambda _issue: None,
        on_event=on_event,
        keep_board=work.board_step(store, on_event),  # type: ignore[arg-type]
    )
    chosen = loop.run_once()
    return (chosen.external_id if chosen else None), events


def test_after_one_look_no_stored_task_differs_from_its_issue() -> None:
    """The loop's own step fills an empty store, and its own count then finds no difference."""
    store = InMemoryStore()
    body = "## Why\n\nA slice.\n\n## Depends on\n\n- #1\n- #2\n"
    _, events = _look_with(store, [_issue(body=body), _ready("7")])
    assert [payload for kind, payload in events if kind == DIFFED] == [{"compared": 2, "differ": 0}]
    numbers = {task.id: task.tracker_numbers for task in store.all_backlog_tasks()}
    assert numbers == {"t-GH-4439": {"github": NUMBER}, "t-GH-7": {"github": 7}}
    task = store.backlog_tasks["t-GH-4439"]
    assert (task.title, task.text, task.priority) == ("Fill the store", body, "P1")
    assert task.labels == ["prio:2", "type:delivery"]
    assert sorted(task.dependencies) == ["t-GH-1", "t-GH-2"]


def test_an_unchanged_look_adds_no_row_and_a_new_title_adds_one_with_only_the_title() -> None:
    """Through whole looks: the same board keeps nothing new, and an edited title keeps the title alone."""
    store = InMemoryStore()
    _look_with(store, [_issue(), _ready("7")])
    before = store.backlog_changes()
    _look_with(store, [_issue(), _ready("7")])
    assert store.backlog_changes() == before
    _look_with(store, [_issue(title="A new title"), _ready("7")])
    [change] = store.backlog_changes()[len(before) :]
    assert (change.task_id, change.changed) == ("t-GH-4439", {"title": "A new title"})


class _RefusingStore(InMemoryStore):
    """A store that can be read, but refuses every save."""

    def save_backlog_task(self, *_args: object, **_kwargs: object) -> None:
        message = "disk full"
        raise OSError(message)


def test_an_inbox_issue_is_left_out_and_a_failed_save_is_one_record() -> None:
    """An outsider's issue is neither stored nor counted; a store that cannot save stops no look."""
    issues = [_issue(in_inbox=True), _ready("7")]
    store = InMemoryStore()
    picked, events = _look_with(store, issues)
    assert [task.id for task in store.all_backlog_tasks()] == ["t-GH-7"]
    assert [payload for kind, payload in events if kind == DIFFED] == [{"compared": 1, "differ": 0}]

    still_picked, events = _look_with(_RefusingStore(), issues)
    assert picked == still_picked == "7"
    failures = [(kind, payload) for kind, payload in events if kind.endswith("_failed")]
    assert failures == [("backlog.fill_failed", {"error": "disk full"})]


def test_a_store_lost_while_the_loop_runs_never_stops_the_whole_board_step() -> None:
    """The fill and the graph share one store; losing it is traced, and the same issue is picked."""
    issues = [_ready("7"), _ready("8")]
    working, _ = _look_with(InMemoryStore(), issues)
    missing, missing_events = _look_with(None, issues)
    lost, lost_events = _look_with(_LostDatabase(), issues)
    assert working is not None
    assert working == missing == lost
    assert "backlog.fill_failed" in [kind for kind, _ in missing_events]
    assert {"backlog.fill_failed", "graph.keep_failed"} <= {kind for kind, _ in lost_events}


def test_a_lost_database_is_traced_and_never_changes_the_pick() -> None:
    """The real store raises the database driver's own error; the look still picks the same issue."""
    working, _ = _picked_with(InMemoryStore())
    lost, events = _picked_with(_LostDatabase())
    assert working is not None
    assert lost == working
    assert "backlog.fill_failed" in events


def test_a_refused_save_leaves_the_database_ready_for_the_next_look(pg_test_dsn: str | None) -> None:
    """PostgreSQL refuses a zero byte; the failure is traced and the shared connection still works."""
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable")
    events: list[str] = []
    with psycopg.connect(pg_test_dsn) as conn:
        store = PostgresStore(conn)
        _pg.wipe_connection(conn, expected=_pg.dbname_of(pg_test_dsn))
        keep = task_mirror.loop_backlog_fill(store, lambda kind, _payload: events.append(kind))
        keep([_issue(1, body="a zero byte \x00")])
        assert events == ["backlog.fill_failed"]
        assert store.load_dependency_graph() == {}
        keep([_issue(1)])
        assert [task.id for task in store.all_backlog_tasks()] == ["t-GH-1"]
        assert events == ["backlog.fill_failed"]


class _RefusingConnection:
    """A stand-in connection that refuses every statement and counts its rollbacks."""

    def __init__(self) -> None:
        self.closed = False
        self.rollbacks = 0

    def cursor(self) -> psycopg.Cursor:
        message = "statement refused"
        raise psycopg.DataError(message)

    def rollback(self) -> None:
        self.rollbacks += 1


def test_a_failed_save_is_rolled_back_in_the_real_store() -> None:
    """The PostgreSQL store ends the failed transaction, so the graph can still be read."""
    conn = _RefusingConnection()
    store = PostgresStore(conn, read_only=True)  # type: ignore[arg-type]
    events: list[str] = []
    task_mirror.loop_backlog_fill(store, lambda kind, _payload: events.append(kind))([_issue()])
    assert events == ["backlog.fill_failed"]
    assert conn.rollbacks == 1
