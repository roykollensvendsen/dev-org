"""The flow watch lifts a named blocker by a reversible rule (issue #3878, epic #3611)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from dev_org.core.flow.blocker_relief import (
    READY_RULE,
    REWORK_RULE,
    SPLIT_RULE,
    Blocker,
    BlockerRelief,
)
from dev_org.core.flow.hold_failing_split import failing_splits
from dev_org.core.labels import NEEDS_HUMAN_LABEL, READY_LABEL
from dev_org.loop_wiring.flow_watch import blocker_relief

SPELLS = Path(__file__).parent / "data" / "idle_spells"

Emitted = list[tuple[str, dict[str, object]]]


class _Board:
    def __init__(self) -> None:
        self.labelled: list[tuple[str, str]] = []

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labelled.append((external_id, label))


def _relief(done: list[tuple[str, str]], emitted: Emitted) -> BlockerRelief:
    board = _Board()
    relief = blocker_relief(
        lambda: board,
        hold=lambda item: done.append(("hold", item)),
        release=lambda item: done.append(("release", item)),
        emit=lambda kind, payload: emitted.append((kind, payload)),
    )
    relief.actions = {**relief.actions, READY_RULE: lambda item: done.append(("ready", item))}
    return relief


RULE_CASES = {
    READY_RULE: (Blocker("3325", ("3454", "3471")), ("ready", "3325")),
    SPLIT_RULE: (
        Blocker("863", ("2198",), labels=frozenset({READY_LABEL}), split_failures=3),
        ("hold", "863"),
    ),
    REWORK_RULE: (
        Blocker(
            "3303",
            ("3181",),
            labels=frozenset({READY_LABEL}),
            open_prerequisites=("1",),
            rework_skipped_for_split=True,
        ),
        ("release", "3303"),
    ),
}


@pytest.mark.parametrize("rule", sorted(RULE_CASES))
def test_each_rule_applies_its_relief_and_records_it(rule: str) -> None:
    """Each rule does its own relief and writes one ``flow.relieved`` with its evidence."""
    blocker, expected = RULE_CASES[rule]
    done: list[tuple[str, str]] = []
    emitted: Emitted = []
    _relief(done, emitted).step(blocker)
    assert done == [expected]
    assert [kind for kind, _ in emitted] == ["flow.relieved"]
    record = emitted[0][1]
    assert (record["rule"], record["blocker"], record["frees"]) == (rule, blocker.item, list(blocker.waiting))
    assert record["evidence"]
    assert record["undo"]


def test_the_wired_ready_relief_adds_the_ready_label_on_the_board() -> None:
    """The flow watch's ready relief writes the ``ready`` label on the board it is handed."""
    board = _Board()
    relief = blocker_relief(lambda: board, hold=print, release=print, emit=lambda *_: None)
    relief.step(Blocker("3325", ("3454",)))
    assert board.labelled == [("3325", READY_LABEL)]


OWNER_CASES = {
    "needs-human": Blocker("1", ("2",), labels=frozenset({NEEDS_HUMAN_LABEL})),
    "proposed-decision": Blocker("1", ("2",), proposed_decision=True),
    "protected-path": Blocker("1", ("2",), protected_paths=("spec/vocabulary.md",)),
}


@pytest.mark.parametrize("case", sorted(OWNER_CASES))
def test_an_owner_decision_is_never_relieved(case: str) -> None:
    """A blocker that waits for the owner is left alone, even when every rule would fit."""
    blocker = OWNER_CASES[case]
    fits_all = Blocker(
        blocker.item,
        blocker.waiting,
        labels=blocker.labels,
        split_failures=9,
        rework_skipped_for_split=True,
        proposed_decision=blocker.proposed_decision,
        protected_paths=blocker.protected_paths,
    )
    done: list[tuple[str, str]] = []
    emitted: Emitted = []
    assert _relief(done, emitted).step(fits_all) is None
    assert done == []
    assert emitted == []


def _records(name: str) -> list[dict[str, object]]:
    lines = (SPELLS / name).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _blocker_3534(records: list[dict[str, object]]) -> Blocker:
    """Issue #863: the clip's split failures, on top of the run issue #3534 counted before it."""
    runs = failing_splits(records, limit=1)
    failures = sum(run.failures for run in runs if run.external_id == "863")
    return Blocker("863", ("2198", "3181", "3361", "3437"), split_failures=failures + 70)


def _blocker_3541(records: list[dict[str, object]]) -> Blocker:
    """Issue #3303: its rework of PR #3345 came back while the issue waited for a split."""
    retried = any(r["event_type"] == "loop.retry_after_review" for r in records)
    return Blocker("3303", ("3181",), labels=frozenset({READY_LABEL}), rework_skipped_for_split=retried)


def _blocker_3606(_records: list[dict[str, object]]) -> Blocker:
    """Issue #3325: every prerequisite closed, never labelled ready, seven issues waiting."""
    return Blocker("3325", ("3454", "3471", "3472", "3489", "3490", "3491", "3492"))


#: Each December clip: the blocker as the board stood, the rule expected, and when the spell began.
REPLAYS = {
    "3534_split_keeps_failing.jsonl": (_blocker_3534, SPLIT_RULE, "2026-12-23T19:55:36+00:00"),
    "3541_rework_behind_split.jsonl": (_blocker_3541, REWORK_RULE, "2026-12-23T12:23:27+00:00"),
    "3606_waits_on_3325.jsonl": (_blocker_3606, READY_RULE, "2026-12-24T06:19:18+00:00"),
}


def _first_relief(name: str) -> tuple[datetime, datetime, dict[str, object]]:
    """Replay a clip pass by pass: the first idle pass, the relief's time, and its record."""
    facts, _rule, began = REPLAYS[name]
    emitted: Emitted = []
    relief, seen, idle = _relief([], emitted), [], None
    for record in _records(name):
        seen.append(record)
        at = datetime.fromisoformat(str(record["occurred_at"]))
        ends_pass = record["event_type"] in ("loop.picked", "loop.no_eligible")
        if not ends_pass or at < datetime.fromisoformat(began):
            continue
        idle = idle or at
        if relief.step(facts(seen)) is not None:
            return idle, at, emitted[0][1]
    message = f"{name} was never relieved"
    raise AssertionError(message)


@pytest.mark.parametrize("name", sorted(REPLAYS))
def test_the_three_december_stalls_are_relieved_in_replay(name: str) -> None:
    """Issues #3534, #3541 and #3606, replayed from their traces, are relieved within 15 minutes."""
    idle, relieved_at, record = _first_relief(name)
    assert relieved_at - idle <= timedelta(minutes=15)
    assert record["rule"] == REPLAYS[name][1]
