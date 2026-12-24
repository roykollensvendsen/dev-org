"""Issue #3622: each relief of an idle spell is recorded with its evidence.

An idle spell (``flow.idle``) names the item most waiting issues wait on.
When a relief acts on that item, the loop records one ``flow.relieved``
holding the spell, the rule that acted, the item, the waiting issues it
frees, and the evidence the rule read.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.stall.idle import IDLE_LIMIT_S, IdleWatch
from dev_org.core.stall.idle_relief import ReliefRecordError, check_relieved

if TYPE_CHECKING:
    from dev_org.core.backlog_groom import GroomNeed

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
    "## Expected files\n\n- src/f{n}.py\n\n## Depends on\n\n{depends}\n"
)
Events = list[tuple[str, dict[str, object]]]
WAITING = [str(n) for n in range(3600, 3607)]


def issue(number: str, *labels: str, depends: str = "") -> BoardIssue:
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"type:delivery", "prio:2", *labels}),
        body=BODY.format(n=number, depends=f"- #{depends}" if depends else "- nothing"),
        dependencies={depends: "open"} if depends else {},
    )


class LateLabeller:
    """The idle groom step: labels the blocker ``ready`` only once the spell has been named."""

    def __init__(self, board: list[BoardIssue], now: list[float]) -> None:
        self.board, self.now = board, now

    def __call__(self, need: GroomNeed) -> bool:
        del need
        return True

    def apply(self, need: GroomNeed) -> bool:
        if self.now[0] <= IDLE_LIMIT_S:
            return False
        index = next(i for i, found in enumerate(self.board) if found.external_id == need.issue.external_id)
        self.board[index] = replace(need.issue, labels=need.issue.labels | {"ready"})
        return True


def _flow(events: Events) -> list[tuple[str, dict[str, object]]]:
    return [(kind, payload) for kind, payload in events if kind.startswith("flow.")]


def test_seven_waiting_on_one_unlabelled_blocker_read_idle_relieved_then_idle_ended() -> None:
    """The real loop: ``flow.idle``, then ``flow.relieved`` by ``blocker_made_ready``, then the end."""
    board = [*(issue(n, "ready", depends="3325") for n in WAITING), issue("3325")]
    now = [0.0]
    events: Events = []
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda chosen: chosen.external_id,
        on_event=lambda kind, payload: events.append((kind, payload)),
        clock=lambda: now[0],
    )
    loop.idle_groom = LateLabeller(board, now)
    loop.run(max_cycles=6, sleep=lambda s: now.__setitem__(0, now[0] + s), interval_s=IDLE_LIMIT_S / 3)

    flow = _flow(events)
    assert [kind for kind, _ in flow] == ["flow.idle", "flow.relieved", "flow.idle_ended"]
    relief = flow[1][1]
    assert relief["rule"] == "blocker_made_ready"
    assert relief["item"] == "3325"
    assert relief["frees"] == WAITING
    assert relief["evidence"] == {"ready_check": "passed", "failing_reasons": []}
    assert relief["spell"]["blocker"] == flow[0][1]["blocker"]  # type: ignore[index]
    assert flow[2][1]["ended_by"] == "picked"


def _named_spell() -> IdleWatch:
    watch = IdleWatch(limit_s=0)
    for number in WAITING[:2]:
        watch.note("loop.skipped", {"external_id": number, "reason": "waits for #3325 to merge"})
    assert [kind for kind, _ in watch.pass_ended(1.0, free_lanes=1, ready=set(WAITING[:2]))] == ["flow.idle"]
    return watch


def test_a_groom_hold_on_the_spells_item_is_recorded_with_its_last_two_errors() -> None:
    watch = _named_spell()
    held = {"external_id": "GH-3325", "kind": "groom", "failures": 2, "error": "b", "errors": ["a", "b"]}

    [(kind, relief)] = watch.note("backlog.groom_held", held)

    assert kind == "flow.relieved"
    assert relief["rule"] == "groom_held"
    assert relief["frees"] == WAITING[:2]
    assert relief["evidence"] == {"kind": "groom", "failures": 2, "errors": ["a", "b"], "error": "b"}
    assert watch.note("backlog.groom_held", held) == []  # one record per spell


def test_a_relief_on_another_item_or_without_a_spell_records_nothing() -> None:
    assert IdleWatch().note("backlog.blocker_ready", {"external_id": "3325"}) == []
    assert _named_spell().note("backlog.blocker_ready", {"external_id": "3999"}) == []


@pytest.mark.parametrize("dropped", ["rule", "item"])
def test_the_schema_check_refuses_a_relieved_record_without_its_rule_or_item(dropped: str) -> None:
    record: dict[str, object] = {
        "spell": {"blocker": "#3325"},
        "rule": "groom_held",
        "item": "3325",
        "frees": [],
        "evidence": {},
    }
    check_relieved(record)
    with pytest.raises(ReliefRecordError, match=dropped):
        check_relieved({key: value for key, value in record.items() if key != dropped})
    with pytest.raises(ReliefRecordError, match=dropped):
        check_relieved({**record, dropped: ""})
