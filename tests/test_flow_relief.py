"""The flow watch lifts a named blocker by a reversible rule (issue #3878)."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from dev_org.core.flow import relief
from dev_org.core.flow.relief import BlockerFacts


@dataclass
class _Board:
    done: list[tuple[str, str]] = field(default_factory=list)

    def mark_ready(self, item: str) -> None:
        self.done.append(("mark_ready", item))

    def hold_split(self, item: str, _error: str) -> None:
        self.done.append(("hold_split", item))

    def release_rework(self, item: str) -> None:
        self.done.append(("release_rework", item))


_CASES = [
    (BlockerFacts("#3325", dependencies={"3300": "closed"}), "blocker_never_ready", "mark_ready"),
    (BlockerFacts("#863", split_failures=3, split_error="boom"), "split-keeps-failing", "hold_split"),
    (
        BlockerFacts("PR #3345", reasons=("it must be split first",)),
        "sent_back_waits_on_split",
        "release_rework",
    ),
]


@pytest.mark.parametrize(("facts", "rule", "action"), _CASES)
def test_each_rule_applies_its_relief_and_records_it(facts: BlockerFacts, rule: str, action: str) -> None:
    board, events = _Board(), []
    got = relief.relieve(facts, ["#1", "#2"], board, lambda kind, p: events.append((kind, p)))
    assert got == rule
    assert board.done == [(action, facts.item)]
    [(kind, payload)] = events
    assert kind == "flow.relieved"
    assert payload["rule"] == rule
    assert payload["blocker"] == facts.item
    assert payload["waiting"] == ["#1", "#2"]
    assert payload["evidence"]


_OWNER = [
    frozenset({"needs:human"}),
    frozenset({relief.DECISION_PROPOSED_LABEL}),
]


@pytest.mark.parametrize("labels", _OWNER)
def test_an_owner_decision_is_never_relieved(labels: frozenset[str]) -> None:
    board, events = _Board(), []
    for facts, _rule, _action in _CASES:
        owned = BlockerFacts(**{**facts.__dict__, "labels": labels})
        protected = BlockerFacts(**{**facts.__dict__, "protected": True})
        for case in (owned, protected):
            assert relief.relieve(case, ["#1"], board, lambda k, p: events.append((k, p))) is None
    assert board.done == []
    assert events == []


def _idle(at: str, item: str, reason: str) -> dict[str, object]:
    groups = [{"item": item, "count": 2, "issues": ["#10", "#11"], "reasons": [reason]}]
    payload = {"waiting": ["#10", "#11"], "groups": groups, "blocker": item, "top_blocker": groups[0]}
    return {"event_type": "flow.idle", "occurred_at": at, "payload": payload}


def _failed(at: str) -> dict[str, object]:
    payload = {"external_id": "GH-863", "kind": "split", "error": "proposal invalid"}
    return {"event_type": "backlog.groom_failed", "occurred_at": at, "payload": payload}


_STALLS = {
    "issue #3534": (
        [
            _failed("2026-12-20T01:00:00+00:00"),
            _failed("2026-12-20T01:10:00+00:00"),
            _failed("2026-12-20T01:20:00+00:00"),
            _idle("2026-12-20T01:30:00+00:00", "#863", "waits for #863 to be split"),
        ],
        BlockerFacts("#863", dependencies={"800": "open"}),
    ),
    "issue #3541": (
        [_idle("2026-12-23T08:00:00+00:00", "PR #3345", "it must be split first")],
        BlockerFacts("PR #3345"),
    ),
    "issue #3606": (
        [_idle("2026-12-23T20:00:00+00:00", "#3325", "waits for #3325 to merge")],
        BlockerFacts("#3325", dependencies={"3300": "closed", "3301": "closed"}),
    ),
}


@pytest.mark.parametrize("stall", sorted(_STALLS))
def test_the_three_december_stalls_are_relieved_in_replay(stall: str) -> None:
    records, board = _STALLS[stall]
    out = relief.replay(records, lambda _item: board)
    assert out, f"{stall} was not relieved"
    first_idle = next(r for r in records if r["event_type"] == "flow.idle")
    assert relief.minutes_between(str(first_idle["occurred_at"]), str(out[0]["occurred_at"])) <= 15
    assert out[0]["blocker"] == board.item
