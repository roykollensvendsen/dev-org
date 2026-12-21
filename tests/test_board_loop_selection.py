"""The board loop's selection rules, in their own module (issue #1915).

The rules that decide which issue the loop picks moved out of the loop's
main file. These tests import them from the new place and show the loop
still picks the same issue on a small board: one issue a live session
holds, one ready issue, and one whose dependency is still open.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.board_loop import loop as loop_module
from dev_org.core.board_loop.selection import IssueSelection, issue_number

if TYPE_CHECKING:
    import pytest

SELECTION_RULES = (
    "_held",
    "_filter_held",
    "_keep_board",
    "_pickable",
    "_select_candidate",
    "_report_waiting_reasons",
    "_unpicked_reason",
    "_record_pick",
)


def _slice(number: str, *, path: str, depends: str = "nothing", **fields: object) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- {path}\n\n## Depends on\n\n- {depends}\n"
    )
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=labels, body=body, **fields)  # type: ignore[arg-type]


def _board() -> list[BoardIssue]:
    held = _slice("1", path="src/a.py")
    ready = _slice("2", path="src/b.py")
    waiting = _slice("3", path="src/c.py", depends="#9", dependencies={"9": "open"})
    return [held, ready, waiting]


def _loop(events: list[tuple[str, dict[str, object]]], delivered: list[str]) -> BoardLoop:
    return BoardLoop(
        fetch=_board,
        deliver=lambda chosen: delivered.append(chosen.external_id),
        on_event=lambda kind, payload: events.append((kind, payload)),
        held_issues=lambda: {"1": "lane-x"},
    )


def test_the_selection_rules_live_in_their_own_module() -> None:
    for name in SELECTION_RULES:
        assert name in vars(IssueSelection), name
        assert name not in vars(BoardLoop), name
    assert issubclass(BoardLoop, IssueSelection)
    assert not hasattr(loop_module, "_issue_number")
    assert issue_number(BoardIssue(external_id="42", title="x")) == 42
    assert issue_number(BoardIssue(external_id="GH-42", title="x")) is None


def test_a_look_picks_the_ready_issue_past_a_held_one_and_a_waiting_one() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    delivered: list[str] = []
    loop = _loop(events, delivered)

    chosen = loop.run_once()

    assert chosen is not None
    assert chosen.external_id == "2"
    assert delivered == ["2"]
    skipped = {
        str(payload["external_id"]): str(payload["reason"])
        for kind, payload in events
        if kind == "loop.skipped"
    }
    assert "lane-x" in skipped["1"]
    assert "3" in skipped
    assert "2" not in skipped
    picked = [payload for kind, payload in events if kind == "loop.picked"]
    assert [payload["external_id"] for payload in picked] == ["2"]
    assert picked[0]["attempt"] == 1
    assert picked[0]["previous_ended"] == "new"


def test_a_down_engine_outranks_broken_checks_in_the_skip_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[tuple[str, dict[str, object]]] = []
    delivered: list[str] = []
    loop = _loop(events, delivered)
    monkeypatch.setattr(loop, "_engine_blocking", lambda: "claude")
    monkeypatch.setattr(loop, "_checks_blocking", lambda: "tests/test_x.py::test_y")

    chosen = loop.run_once()

    assert chosen is None
    assert delivered == []
    assert not [payload for kind, payload in events if kind == "loop.picked"]
    skipped = [
        (str(payload["external_id"]), str(payload["reason"]))
        for kind, payload in events
        if kind == "loop.skipped" and payload["external_id"] != "1"
    ]
    engine_reason = "the model engine 'claude' is still down"
    assert skipped == [("2", engine_reason), ("3", engine_reason)]
