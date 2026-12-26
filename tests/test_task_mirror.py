"""Each look of the loop saves the open issues as backlog tasks, beside the pick (issue #4477).

These tests run real looks of the board loop with the whole board step the
``work`` command builds, so they fail when the save is not wired in.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

import psycopg

from dev_org.backlog.fill import AUTHOR
from dev_org.commands import work
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop.loop import BoardLoop
from dev_org.core.task_diff import DIFFED
from dev_org.loop_wiring import task_mirror
from dev_org.state import InMemoryStore

if TYPE_CHECKING:
    from collections.abc import Callable

#: Long enough for a busy machine; a passing test never waits this long.
PATIENCE_S = 30
BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/{number}.py\n\n## Depends on\n\n- nothing\n"
)
LABELS = frozenset({"ready", "type:delivery", "prio:2"})


def _issue(number: str, **changes: Any) -> BoardIssue:
    fields = {"title": f"Issue {number}", "labels": LABELS, "body": BODY.format(number=number), **changes}
    return BoardIssue(external_id=number, **fields)


class _Looks:
    """The loop's board step on ``open_store``, run for one look at a time."""

    def __init__(self, open_store: Callable[[], Any]) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []
        self.step = work.board_step(open_store, self._note)

    def _note(self, kind: str, payload: dict[str, object]) -> None:
        self.events.append((kind, payload))

    def look(self, *issues: BoardIssue) -> str | None:
        """One real look at ``issues``; the number of the issue it picked."""
        loop = BoardLoop(
            fetch=lambda: list(issues),
            deliver=lambda _issue: None,
            on_event=self._note,
            keep_board=self.step,
        )
        chosen = loop.run_once()
        return chosen.external_id if chosen else None

    def saved(self) -> None:
        """Wait for the save this look started."""
        for thread in threading.enumerate():
            if thread.name == task_mirror.THREAD_NAME:
                thread.join(PATIENCE_S)

    def of(self, prefix: str) -> list[tuple[str, dict[str, object]]]:
        """The journal records whose kind starts with ``prefix``."""
        return [(kind, payload) for kind, payload in self.events if kind.startswith(prefix)]


def test_a_look_saves_each_issue_once() -> None:
    """Every open issue of a look is a stored task; the same look again adds no change record."""
    store = InMemoryStore()
    looks = _Looks(lambda: store)
    for _ in range(2):
        looks.look(_issue("7"), _issue("8"))
        looks.saved()

        assert [task.id for task in store.all_backlog_tasks()] == ["t-GH-7", "t-GH-8"]
        assert [change.task_id for change in store.backlog_changes()] == ["t-GH-7", "t-GH-8"]
    assert looks.of("backlog.") == [(DIFFED, {"compared": 2, "differ": 0})] * 2


def test_a_changed_issue_adds_one_change_record() -> None:
    """A new text and a new label between two looks give one record with those two fields only."""
    store = InMemoryStore()
    looks = _Looks(lambda: store)
    looks.look(_issue("7"), _issue("8"))
    looks.saved()
    before = store.backlog_changes()

    looks.look(_issue("7", body="A new text.", labels=LABELS | {"area:loop"}), _issue("8"))
    looks.saved()

    [added] = store.backlog_changes()[len(before) :]
    assert (added.task_id, added.changed_by) == ("t-GH-7", AUTHOR)
    assert added.changed == {"text": "A new text.", "labels": sorted(LABELS | {"area:loop"})}
    assert added.changed_at >= before[-1].changed_at


class _SlowLostStore(InMemoryStore):
    """A database that answers nothing until ``gives_up`` is set, and is then found lost."""

    def __init__(self, gives_up: threading.Event) -> None:
        super().__init__()
        self.gives_up = gives_up
        self.asked = 0

    def save_backlog_task(self, *_args: object, **_kwargs: object) -> None:
        self.asked += 1
        self.gives_up.wait(PATIENCE_S)
        message = "the connection is closed"
        raise psycopg.OperationalError(message)


def test_an_unreachable_store_never_stops_the_look() -> None:
    """The pick is made while the save still hangs; the lost store then gives one journal record."""
    gives_up = threading.Event()
    store = _SlowLostStore(gives_up)
    looks = _Looks(lambda: store)
    try:
        assert looks.look(_issue("7"), _issue("8")) == "7"
        assert looks.of("backlog.") == []  # the look ended before the store gave up
        assert looks.look(_issue("7"), _issue("8")) == "7"
    finally:
        gives_up.set()
    looks.saved()

    assert looks.of("backlog.") == [("backlog.fill_failed", {"error": "the connection is closed"})]
    assert store.asked == 1  # the second look left the running save alone


def test_a_missing_store_gives_one_journal_record_and_the_same_pick() -> None:
    """A database that never answered at start is written to the journal, and the loop still picks."""
    looks = _Looks(lambda: None)

    assert looks.look(_issue("7"), _issue("8")) == "7"
    looks.saved()

    assert looks.of("backlog.") == [("backlog.fill_failed", {"reason": "the backlog store is unreachable"})]


def test_a_graph_that_cannot_be_kept_never_stops_the_look() -> None:
    """The dependency graph is kept in the look itself; losing its store is only written down."""

    class Lost(InMemoryStore):
        def load_dependency_graph(self) -> dict[int, tuple[int, ...]]:
            message = "the connection is closed"
            raise psycopg.OperationalError(message)

    looks = _Looks(Lost)

    assert looks.look(_issue("7"), _issue("8")) == "7"
    looks.saved()

    assert looks.of("graph.") == [("graph.keep_failed", {"error": "the connection is closed"})]


def test_the_save_never_shares_a_store_with_the_look() -> None:
    """Two threads on one database connection would share a transaction, so each gets its own store."""
    opened: list[InMemoryStore] = []

    def open_store() -> InMemoryStore:
        opened.append(InMemoryStore())
        return opened[-1]

    looks = _Looks(open_store)
    looks.look(_issue("7"))
    looks.saved()

    tasks, graph = opened
    assert [task.id for task in tasks.all_backlog_tasks()] == ["t-GH-7"]
    assert graph.all_backlog_tasks() == []
    assert set(graph.load_dependency_graph()) == {7}
