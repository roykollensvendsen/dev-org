"""A label outside the label table changes no pick and is never written (BOARD-R9, BOARD-R11, issue #6453).

The loop knows only the labels of BOARD-R9's table. A label somebody else
put on an issue, such as ``good first issue``, must neither raise nor lower
the issue in the pick, nor change why another issue waits, and no look of
the loop may add, take off or rename it.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

import pytest
from tests.loop_lanes import wait_for_lanes

from dev_org.core.board.loop.already_on_main import AlreadyOnMain
from dev_org.core.board.loop.board_loop import BoardLoop, holding_label_writes
from dev_org.core.board.loop.limits import Places
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import KNOWN_LABELS

if TYPE_CHECKING:
    from collections.abc import Callable

#: Labels that are in no row of the table: GitHub's defaults and the words BOARD-R11 names.
UNKNOWN_LABELS = ("good first issue", "bug", "wontfix", "policy", "mandate", "team:blue")

_LANES = 1
_PLACES = Places(count=_LANES, short="memory", free="fixed by the test")

Events = list[tuple[str, dict[str, object]]]


def _body(files: str = "src/x.py", depends: str = "nothing") -> str:
    return (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- {files}\n\n## Depends on\n\n- {depends}\n"
    )


def _issue(number: str, labels: set[str], *, files: str = "src/x.py", depends: str = "nothing") -> BoardIssue:
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset(labels),
        has_open_pr=False,
        has_branch=False,
        body=_body(files, depends),
        dependencies={},
    )


def _board() -> list[BoardIssue]:
    """A board with an issue to pick and issues that wait for several reasons."""
    return [
        _issue("10", {"ready", "type:delivery", "prio:2"}, files="src/a.py"),
        _issue("11", {"ready", "type:delivery", "prio:1"}, files="src/b.py"),
        _issue("12", {"type:delivery", "prio:1"}, files="src/c.py"),
        _issue("13", {"ready", "type:delivery", "prio:1", "needs:human"}, files="src/d.py"),
        _issue("14", {"ready", "type:epic"}, files="src/e.py"),
        dataclasses.replace(
            _issue("15", {"ready", "type:delivery", "prio:3"}, files="src/f.py"), has_open_pr=True
        ),
    ]


def _with_label(board: list[BoardIssue], label: str) -> list[BoardIssue]:
    """The same board with ``label`` on every issue, and nothing else changed."""
    return [dataclasses.replace(item, labels=item.labels | {label}) for item in board]


def _run(
    board: list[BoardIssue], deliver: Callable[[BoardIssue], object], cycles: int = 2
) -> tuple[BoardLoop, Events]:
    events: Events = []
    loop = BoardLoop(
        fetch=lambda: board,
        deliver=deliver,
        on_event=lambda kind, payload: events.append((kind, payload)),
        max_concurrent=_LANES,
        places=lambda: _PLACES,
    )
    loop.run(max_cycles=cycles, sleep=wait_for_lanes, interval_s=60)
    return loop, events


def _picks(events: Events) -> list[str]:
    return [str(payload["external_id"]) for kind, payload in events if kind == "loop.picked"]


def _skips(events: Events) -> list[tuple[str, str]]:
    return sorted((str(p["external_id"]), str(p["reason"])) for kind, p in events if kind == "loop.skipped")


def _pick_and_skips(board: list[BoardIssue]) -> tuple[list[str], list[tuple[str, str]]]:
    _, events = _run(board, lambda chosen: f"pr-{chosen.external_id}")
    return _picks(events), _skips(events)


@pytest.mark.parametrize("label", UNKNOWN_LABELS)
def test_an_unknown_label_gives_the_same_pick_and_skip_reasons(label: str) -> None:
    """Two boards that differ only in a label outside the table are picked and skipped alike."""
    assert label not in KNOWN_LABELS
    plain = _pick_and_skips(_board())
    labelled = _pick_and_skips(_with_label(_board(), label))
    assert plain[0] == ["11", "10"], "the plain board picks by priority"
    assert plain[1], "the plain board names the issues that wait"
    assert labelled == plain


class _RecordingBoard:
    """The board actions a verdict writes through, each write recorded instead of sent."""

    def __init__(self) -> None:
        self.writes: list[tuple[str, str, str]] = []

    def comment(self, external_id: str, body: str) -> None:
        self.writes.append(("comment", external_id, body))

    def remove_label(self, external_id: str, label: str) -> None:
        self.writes.append(("remove_label", external_id, label))

    def close_as_duplicate(self, external_id: str, of_issue: int) -> None:
        self.writes.append(("close", external_id, str(of_issue)))


class _NoCommitsError(RuntimeError):
    """GitHub's 422 for a branch with no commit on top of main, as a delivery raises it."""


def _deliver_nothing(_chosen: BoardIssue) -> str:
    message = "No commits between main and the branch; already on main in commit abc1234"
    raise _NoCommitsError(message)


def _label_writes(writes: list[tuple[str, str, str]]) -> list[str]:
    return [label for action, _, label in writes if action == "remove_label"]


def test_a_look_adds_removes_and_renames_no_unknown_label() -> None:
    """The loop's own label write, taking ``ready`` off work on main, never names a foreign label."""
    board = _with_label(_board(), "good first issue")
    before = {item.external_id: item.labels for item in board}
    recorder = _RecordingBoard()
    events: Events = []
    loop = BoardLoop(
        fetch=lambda: board,
        deliver=_deliver_nothing,
        on_event=lambda kind, payload: events.append((kind, payload)),
        max_concurrent=_LANES,
        places=lambda: _PLACES,
    )
    loop.already_on_main = holding_label_writes(AlreadyOnMain(board=recorder), loop.label_writes)
    loop.run(max_cycles=2, sleep=wait_for_lanes, interval_s=60)

    written = _label_writes(recorder.writes)
    assert written, "the loop took no label off, so the test proves nothing"
    assert set(written) == {"ready"}, f"the loop wrote these labels: {written}"
    assert {item.external_id: item.labels for item in board} == before
    assert not [p for kind, p in events if kind.startswith("board.label") and p["label"] not in KNOWN_LABELS]
