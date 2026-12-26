"""Each look of the board loop saves its open issues as backlog tasks (issue #4477).

Step 2 of the own-backlog plan (docs/design/own-backlog.md): GitHub still
decides, and the store gets a whole task for every open issue at each look,
with one kept change for each save that changes something.
"""

from __future__ import annotations

from typing import Any

from dev_org.commands import work
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop.loop import BoardLoop
from dev_org.state import InMemoryStore


def _ready(number: str, **overrides: Any) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- src/{number}.py\n\n## Depends on\n\n- nothing\n"
    )
    fields: dict[str, Any] = {
        "external_id": number,
        "title": f"Issue {number}",
        "labels": frozenset({"ready", "type:delivery", "prio:2"}),
        "body": body,
    }
    fields.update(overrides)
    return BoardIssue(**fields)


class _Board:
    """The open issues the loop reads at its next look, changed between looks."""

    def __init__(self, issues: list[BoardIssue]) -> None:
        self.issues = issues

    def fetch(self) -> list[BoardIssue]:
        return list(self.issues)


def _loop(board: _Board, store: object, events: list[tuple[str, dict[str, object]]]) -> BoardLoop:
    """A real board loop whose each look runs the work command's board step on ``store``."""

    def on_event(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    return BoardLoop(
        fetch=board.fetch,
        deliver=lambda _chosen: None,
        on_event=on_event,
        keep_board=work.board_step(store, on_event),  # type: ignore[arg-type]
    )


def test_a_look_saves_each_issue_once() -> None:
    """Every open issue the look read is a stored task, and an unchanged issue adds no change."""
    store = InMemoryStore()
    board = _Board([_ready("7"), _ready("8")])
    loop = _loop(board, store, [])

    loop.run_once()
    loop.run_once()

    assert [task.id for task in store.all_backlog_tasks()] == ["t-GH-7", "t-GH-8"]
    assert [change.task_id for change in store.backlog_changes()] == ["t-GH-7", "t-GH-8"]


def test_a_changed_issue_adds_one_change_record() -> None:
    """A change to an issue's text and labels between looks keeps one record of only those fields."""
    store = InMemoryStore()
    board = _Board([_ready("7"), _ready("8")])
    loop = _loop(board, store, [])
    loop.run_once()

    labels = frozenset({"ready", "type:delivery", "prio:2", "area:loop"})
    board.issues = [_ready("7", body="A new text.", labels=labels), _ready("8")]
    loop.run_once()

    [_, _, change] = store.backlog_changes()
    assert change.task_id == "t-GH-7"
    assert change.changed == {"text": "A new text.", "labels": sorted(labels)}


class _Unreachable:
    """A store whose database cannot be reached at any read or save."""

    def __getattr__(self, _name: str) -> Any:
        def lost(*_args: object, **_kwargs: object) -> None:
            message = "the hub's database is out of reach"
            raise ConnectionError(message)

        return lost


def test_an_unreachable_store_never_stops_the_look() -> None:
    """A store out of reach writes one journal record, and the look still picks the same issue."""
    reached: list[tuple[str, dict[str, object]]] = []
    lost: list[tuple[str, dict[str, object]]] = []
    picked = _loop(_Board([_ready("7")]), InMemoryStore(), reached).run_once()

    chosen = _loop(_Board([_ready("7")]), _Unreachable(), lost).run_once()

    assert picked is not None
    assert chosen is not None
    assert chosen.external_id == picked.external_id
    failures = [payload for kind, payload in lost if kind == "backlog.fill_failed"]
    assert failures == [{"error": "the hub's database is out of reach"}]
    assert all(kind != "backlog.fill_failed" for kind, _ in reached)
