"""The flow watch marks ready the issue most waiting issues wait on (issue #3810, epic #3611)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from dev_org.core.board import BoardIssue
from dev_org.core.flow.top_blocker import top_blocker
from dev_org.core.stall.idle import IdleWatch
from dev_org.loop_wiring.stall_facts import blocker_relief

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
    "## Expected files\n\n- src/{n}.py\n\n## Depends on\n\n{depends}\n"
)
TRACE = Path(__file__).parent / "data" / "idle_spells" / "3606_waits_on_3325.jsonl"
Events = list[tuple[str, dict[str, object]]]


def _issue(number: str, *labels: str, depends: str = "", body: str = BODY) -> BoardIssue:
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"type:delivery", "prio:2", *labels}),
        body=body.format(n=number, depends=f"- #{depends}" if depends else "- nothing"),
        dependencies={depends: "open"} if depends else {},
    )


class _Board:
    """A board that remembers the labels added and removed."""

    def __init__(self) -> None:
        self.added: list[tuple[str, str]] = []

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.added.append((external_id, label))

    def remove_issue_label(self, external_id: str, label: str) -> None:
        del external_id, label


def _spell(item: str, waiting: list[str]) -> dict[str, object]:
    return {"top_blocker": {"item": item, "count": len(waiting), "issues": waiting}}


def _relieve(board_issues: list[BoardIssue], spell: dict[str, object]) -> tuple[_Board, Events]:
    board, events = _Board(), []
    relief = blocker_relief(lambda: board_issues, lambda: board, lambda k, p: events.append((k, p)))
    relief.on_idle(spell)
    return board, events


def test_the_watch_marks_ready_the_blocker_of_most_waiting_issues() -> None:
    """A slice lacking only ``ready`` is labelled; one ``flow.relieved`` names rule, blocker, waiters."""
    issues = [_issue(n, "ready", depends="10") for n in ("11", "12", "13")] + [_issue("10")]
    board, events = _relieve(issues, _spell("#10", ["11", "12", "13"]))
    assert board.added == [("10", "ready")]
    assert [kind for kind, _ in events] == ["flow.relieved"]
    payload = events[0][1]
    assert (payload["rule"], payload["item"], payload["frees"]) == (
        "blocker_never_ready",
        "10",
        ["11", "12", "13"],
    )


def test_the_watch_leaves_a_blocker_that_is_not_a_slice() -> None:
    """A blocker with ``needs:human``, or without the slice sections, is left alone."""
    waiters = [_issue(n, "ready", depends="10") for n in ("11", "12")]
    for blocker in (_issue("10", "needs:human"), _issue("10", body="## Why\n\nNo list.\n")):
        board, events = _relieve([*waiters, blocker], _spell("#10", ["11", "12"]))
        assert board.added == []
        assert events == []


def _records() -> list[dict[str, object]]:
    lines = TRACE.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _board_of_3606() -> list[BoardIssue]:
    """Issue #3325 as a slice lacking ``ready``, and the issues the trace says wait for it."""
    waiting = {
        str(r["payload"]["external_id"])  # type: ignore[index]
        for r in _records()
        if "waits for #3325" in str(r["payload"].get("reason") or "")  # type: ignore[attr-defined]
    }
    return [*(_issue(n, "ready", depends="3325") for n in sorted(waiting)), _issue("3325")]


@pytest.mark.xfail(
    strict=True, reason="the idle watch does not yet name the short, interrupted spell of issue #3606"
)
def test_the_stall_of_issue_3606_is_relieved_from_its_trace() -> None:
    """Replayed through the idle watch, the relief follows the first ``flow.idle`` within 15 minutes."""
    watch, board, issues = IdleWatch(top_blocker=top_blocker), _Board(), _board_of_3606()
    relieved: list[datetime] = []
    first_idle: list[datetime] = []
    for record in _records():
        kind, payload = str(record["event_type"]), record["payload"]
        at = datetime.fromisoformat(str(record["occurred_at"]))
        assert isinstance(payload, dict)
        events = watch.note(kind, payload)
        if kind in ("loop.picked", "loop.no_eligible"):
            events += watch.pass_ended(at.timestamp(), free_lanes=1, ready={"3454"})
        for event, sent in events:
            if event != "flow.idle":
                continue
            first_idle.append(at)
            relief = blocker_relief(lambda: issues, lambda: board, lambda *_: None)
            if relief.on_idle(sent):
                relieved.append(at)
    assert first_idle
    assert relieved
    assert relieved[0] - first_idle[0] <= timedelta(minutes=15)
    assert ("3325", "ready") in board.added
