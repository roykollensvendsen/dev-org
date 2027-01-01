"""Each look of the loop saves its open issues as backlog tasks (issue #4477).

Step 2 of the own-backlog plan (docs/design/own-backlog.md): the store gets
the tasks at every look while GitHub still decides. Each test runs a real
look of the board loop with the board step the work command builds.
"""

from __future__ import annotations

from typing import Any

from dev_org.core.board.loop.board_loop.loop import BoardLoop
from dev_org.entries.commands import work
from dev_org.foundation.state import InMemoryStore
from dev_org.model.board.board import BoardIssue

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/a.py\n\n## Depends on\n\n- nothing\n"
)


def _issue(number: int, **overrides: Any) -> BoardIssue:
    fields: dict[str, Any] = {
        "external_id": str(number),
        "title": f"Issue {number}",
        "body": BODY,
        "labels": frozenset({"ready", "type:delivery", "prio:2"}),
    }
    fields.update(overrides)
    return BoardIssue(**fields)


def _look(store: object, issues: list[BoardIssue]) -> tuple[str | None, list[tuple[str, dict[str, object]]]]:
    """One real look of the loop with the work command's board step; the pick and the events."""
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


def test_a_look_saves_each_issue_once() -> None:
    """Every open issue read is a stored task, and a second look of the same board adds no change."""
    store = InMemoryStore()
    board = [_issue(7), _issue(8)]
    _look(store, board)
    assert [task.id for task in store.all_backlog_tasks()] == ["t-GH-7", "t-GH-8"]
    first = store.backlog_changes()
    assert len(first) == 2
    _look(store, board)
    assert store.backlog_changes() == first


def test_a_changed_issue_adds_one_change_record() -> None:
    """A new text and new labels on one issue keep exactly one change, holding only those fields."""
    store = InMemoryStore()
    _look(store, [_issue(7), _issue(8)])
    before = len(store.backlog_changes())
    edited = _issue(
        7, body=BODY + "\nMore.\n", labels=frozenset({"ready", "type:delivery", "prio:2", "area:x"})
    )
    _look(store, [edited, _issue(8)])
    [change] = store.backlog_changes()[before:]
    assert change.task_id == "t-GH-7"
    assert set(change.changed) == {"text", "labels"}


class _UnreachableStore(InMemoryStore):
    """A store whose database cannot be reached on any save."""

    def save_backlog_task(self, *_args: object, **_kwargs: object) -> None:
        message = "the connection is closed"
        raise ConnectionError(message)


def test_an_unreachable_store_never_stops_the_look() -> None:
    """A store out of reach writes one journal record, and the look picks what it would have picked."""
    board = [_issue(7), _issue(8)]
    working, _ = _look(InMemoryStore(), board)
    for store in (None, _UnreachableStore()):
        picked, events = _look(store, board)
        failures = [kind for kind, _ in events if kind == "backlog.fill_failed"]
        assert picked == working is not None
        assert failures == ["backlog.fill_failed"]
