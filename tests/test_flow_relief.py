"""The flow watch marks ready the issue most waiting issues wait on (issue #3810, epic #3611)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.flow.top_blocker import top_blocker
from dev_org.core.stall.idle import IDLE_LIMIT_S, IdleWatch
from dev_org.loop_wiring.stall_facts import blocker_relief, idle_relief

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
    "## Expected files\n\n- src/{n}.py\n\n## Depends on\n\n{depends}\n"
)
TRACE = Path(__file__).parent / "data" / "idle_spells" / "3606_waits_on_3325.jsonl"
Events = list[tuple[str, dict[str, object]]]

#: The seven ready issues issue #3606 names as waiting for #3325 to merge, 24 December.
WAITING_ON_3325 = ("3454", "3471", "3472", "3489", "3490", "3491", "3492")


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


def _passes() -> list[tuple[datetime, dict[str, str], bool]]:
    """The clip's pick passes: when each ended, the skip reasons it saw, and whether it picked."""
    passes: list[tuple[datetime, dict[str, str], bool]] = []
    skipped: dict[str, str] = {}
    for record in _records():
        kind, payload = str(record["event_type"]), record["payload"]
        assert isinstance(payload, dict)
        if kind == "loop.skipped":
            skipped[str(payload["external_id"])] = str(payload.get("reason") or "")
        elif kind in ("loop.picked", "loop.no_eligible"):
            at = datetime.fromisoformat(str(record["occurred_at"]))
            passes.append((at, skipped, kind == "loop.picked"))
            skipped = {}
    return passes


def _stalled_passes() -> list[tuple[datetime, dict[str, str], bool]]:
    """The clip's passes with the seven waiters of issue #3606, the last one repeated until 06.52 UTC.

    The kept clip stops at 06.30, though the stall it shows ran on to 06.52 (issue #3606).
    """
    waiting = dict.fromkeys(WAITING_ON_3325, "waits for #3325 to merge")
    passes = [(at, skips | waiting, picked) for at, skips, picked in _passes()]
    at, last, _ = passes[-1]
    end = at.replace(minute=52, second=0)
    while at < end:
        at += timedelta(minutes=1)
        passes.append((at, last, False))
    return passes


def _pass_events(watch: IdleWatch, at: datetime, skips: dict[str, str], *, picked: bool) -> Events:
    """Note one pass's skips and pick in the watch, and return what closing the pass records."""
    for external_id, reason in skips.items():
        watch.note("loop.skipped", {"external_id": external_id, "reason": reason})
    if picked:
        watch.note("loop.picked", {})
    return watch.pass_ended(at.timestamp(), free_lanes=1, ready=set(WAITING_ON_3325))


def test_the_stall_of_issue_3606_is_relieved_from_its_trace() -> None:
    """Replayed through the idle watch, the relief follows the first ``flow.idle`` within 15 minutes."""
    watch, board = IdleWatch(top_blocker=top_blocker), _Board()
    issues = [*(_issue(n, "ready", depends="3325") for n in WAITING_ON_3325), _issue("3325")]
    relieve = idle_relief(lambda: issues, lambda: board)
    first_idle: list[datetime] = []
    relieved: list[tuple[datetime, dict[str, object]]] = []
    moment: list[datetime] = []

    def record(_kind: str, payload: dict[str, object]) -> None:
        relieved.append((moment[-1], payload))

    for at, skips, picked in _stalled_passes():
        moment.append(at)
        for _, sent in [e for e in _pass_events(watch, at, skips, picked=picked) if e[0] == "flow.idle"]:
            first_idle.append(at)
            relieve(sent, record)
    assert first_idle
    assert [payload["item"] for _, payload in relieved] == ["3325"]
    assert relieved[0][0] - first_idle[0] <= timedelta(minutes=15)
    assert relieved[0][1]["frees"] == list(WAITING_ON_3325)
    assert board.added == [("3325", "ready")]


def test_the_board_loop_relieves_a_named_spell_through_its_wired_step() -> None:
    """The real loop hands its ``flow.idle`` to the relief, which labels the blocker and closes the spell."""
    events: Events = []
    board, now = _Board(), [0.0]
    issues = [*(_issue(n, "ready", depends="3325") for n in ("3600", "3601", "3602")), _issue("3325")]
    loop = BoardLoop(
        fetch=lambda: issues,
        deliver=lambda _issue: None,
        on_event=lambda event_type, payload: events.append((event_type, payload)),
        clock=lambda: now[0],
    )
    loop.idle_relief = idle_relief(lambda: issues, lambda: board)
    loop.run(max_cycles=5, sleep=lambda s: now.__setitem__(0, now[0] + s), interval_s=IDLE_LIMIT_S / 3)
    relieved = [payload for kind, payload in events if kind == "flow.relieved"]
    assert board.added == [("3325", "ready")]
    assert [(p["rule"], p["item"], p["frees"]) for p in relieved] == [
        ("blocker_never_ready", "3325", ["3600", "3601", "3602"])
    ]


def test_a_board_that_cannot_be_labelled_is_recorded_and_the_loop_goes_on() -> None:
    """A failed label write records ``flow.relief_failed`` and no ``flow.relieved``."""

    class _Refusing(_Board):
        def add_issue_label(self, external_id: str, label: str) -> None:
            msg = f"the GitHub App id or key is missing, so {label} is not on {external_id}"
            raise RuntimeError(msg)

    events: Events = []
    relieve = idle_relief(lambda: [_issue("10")], _Refusing)
    assert relieve(_spell("#10", ["11"]), lambda k, p: events.append((k, p))) is False
    assert [kind for kind, _ in events] == ["flow.relief_failed"]
