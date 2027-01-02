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

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.flow.flow.unexplained import RELIEF_RULE, explaining_rule
from dev_org.core.observe.watch.idle_watch.idle import IDLE_LIMIT_S, IdleWatch
from dev_org.core.observe.watch.idle_watch.idle_relief import (
    SPLIT_FIRST,
    SPLIT_RULES,
    ReliefRecordError,
    check_relieved,
)
from dev_org.core.plan.groom.groom_step import GroomStep
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from dev_org.model.backlog.backlog_groom import GroomNeed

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

    def step(self) -> GroomStep:
        """The labeller as the loop is handed it, with its ``apply``."""
        return GroomStep(self, apply=self.apply)


def _flow(events: Events) -> list[tuple[str, dict[str, object]]]:
    return [(kind, payload) for kind, payload in events if kind.startswith("flow.")]


def test_seven_waiting_on_one_unlabelled_blocker_read_idle_relieved_then_idle_ended() -> None:
    """The real loop: ``flow.idle``, then one ``flow.relieved`` by the groomer (issue #3681), then the end."""
    board = [*(issue(n, "ready", depends="3325") for n in WAITING), issue("3325")]
    now = [0.0]
    events: Events = []
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda chosen: chosen.external_id,
        on_event=lambda kind, payload: events.append((kind, payload)),
        clock=lambda: now[0],
    )
    loop.idle_groom = LateLabeller(board, now).step()
    loop.run(max_cycles=6, sleep=lambda s: now.__setitem__(0, now[0] + s), interval_s=IDLE_LIMIT_S / 3)

    flow = _flow(events)
    assert [kind for kind, _ in flow] == ["flow.idle", "flow.relieved", "flow.idle_ended"]
    relief = flow[1][1]
    assert relief["rule"] == "blocker_never_ready"
    assert relief["item"] == "3325"
    assert relief["frees"] == WAITING
    assert relief["evidence"]["ready_check"] == "passed"  # type: ignore[index]
    assert f"#{relief['item']}" == flow[0][1]["blocker"]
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


def _split_spell() -> IdleWatch:
    watch = IdleWatch(limit_s=0)
    for number in WAITING[:3]:
        watch.note("loop.skipped", {"external_id": number, "reason": SPLIT_FIRST})
    [(kind, spell)] = watch.pass_ended(1.0, free_lanes=1, ready=set(WAITING[:3]))
    assert (kind, spell["blocker"]) == ("flow.idle", SPLIT_FIRST)
    return watch


@pytest.mark.parametrize("event", sorted(SPLIT_RULES))
def test_a_split_carried_out_or_kept_whole_relieves_a_spell_waiting_on_splits(event: str) -> None:
    """Issue #6469: the groomer ending one issue's split wait relieves the spell named after that wait."""
    watch = _split_spell()

    [(kind, relief)] = watch.note(event, {"external_id": "GH-3601", "title": "issue 3601"})

    assert kind == "flow.relieved"
    assert relief["rule"] == SPLIT_RULES[event]
    assert (relief["item"], relief["frees"]) == ("3601", ["3601"])
    assert relief["spell"]["blocker"] == SPLIT_FIRST  # type: ignore[index]
    assert watch.note(event, {"external_id": "3602"}) == []  # one record per spell


def test_a_split_of_an_issue_the_spell_did_not_name_records_nothing() -> None:
    assert _split_spell().note("split.carried_out", {"external_id": "3999"}) == []
    assert _named_spell().note("split.carried_out", {"external_id": WAITING[0]}) == []


#: The ``flow.idle`` record of issue #6469's evidence: one skip reason of each group, and its issues.
EVIDENCE_GROUPS: list[tuple[str, str]] = [
    (
        SPLIT_FIRST,
        (
            "5568 6330 6305 5901 5764 5444 5423 5383 5363 5297 5215 5211 5020 5015 4945 4893 4872 4471 "
            "4466 4397 4194 3855 3805"
        ),
    ),
    (
        "its expected files overlap a delivery in flight: #6378 holds tests/test_cli_show.py",
        "6261 6410 6445 6446 6447",
    ),
    ("it needs a human decision", "5153 5008 4923 4289"),
    ("waits for #5784 to merge", "5954 5944 5879"),
    ("waits for #782 to merge", "788 784 783"),
    ("it stopped after its last attempt; the groomer takes it", "6046 5248 5093"),
    ("waits for #4397 to merge", "5599 4506"),
    ("waits for #5093 to merge", "5234 5233"),
    ("waits for #653 to merge", "5531 5209"),
    ("waits for #785 to merge", "787 786"),
    ("it already has an open PR", "6449 4228"),
    ("waits for a diagnosis of its last failure", "4329 3766"),
    ("#418 closed, not done", "420"),
    ("waits for #4289 to merge", "4297"),
    ("waits for #4329 to merge", "4464"),
    ("waits for #4587 to merge", "5791"),
    (
        "its expected files overlap a delivery in flight: #6437 holds src/dev_org/core/observe/quality/quality/renames.toml",
        "6439",
    ),
    ("waits for #6448 to merge", "6451"),
    ("waits for #6449 to merge", "6450"),
    ("waits for #784 to merge", "785"),
    ("waits for #788 to merge", "789"),
    ("its draft waits on CI", "6448"),
    ("not exactly one priority (found none)", "4647"),
]
EVIDENCE_IDLE_S = 843.538


def _replayed_spell() -> tuple[IdleWatch, dict[str, object]]:
    """Feed the evidence's skips to a real watch until it names the spell the evidence recorded."""
    watch = IdleWatch(limit_s=IDLE_LIMIT_S)
    waiting = {number: reason for reason, issues in EVIDENCE_GROUPS for number in issues.split()}
    for number, reason in waiting.items():
        watch.note("loop.skipped", {"external_id": number, "reason": reason})
    assert watch.pass_ended(0.0, free_lanes=1, ready=set(waiting)) == []
    for number, reason in waiting.items():
        watch.note("loop.skipped", {"external_id": number, "reason": reason})
    [(kind, spell)] = watch.pass_ended(EVIDENCE_IDLE_S + 60, free_lanes=1, ready=set(waiting))
    assert kind == "flow.idle"
    return watch, spell


def test_the_replayed_evidence_spell_is_relieved_by_the_groomers_first_split() -> None:
    """Issue #6469: the spell of 31.12 waited on splits; the groomer's split now relieves it, and no lesson is due."""
    watch, spell = _replayed_spell()
    assert spell["blocker"] == SPLIT_FIRST
    assert spell["waiting"] == sorted(n for _, issues in EVIDENCE_GROUPS for n in issues.split())

    [(kind, relief)] = watch.note("split.carried_out", {"external_id": "5568", "title": "issue 5568"})

    assert (kind, relief["rule"], relief["frees"]) == ("flow.relieved", "split_carried_out", ["5568"])
    records = [{"event_type": "flow.idle", "payload": spell}, {"event_type": kind, "payload": relief}]
    assert explaining_rule(records, SPLIT_FIRST) == RELIEF_RULE
    assert explaining_rule(records[:1], SPLIT_FIRST) is None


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
