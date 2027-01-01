"""Simple issues start on Claude Code's simple model while the other engine is away (issue #5312)."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.loop.board_loop.engine_lanes import EngineLanes
from dev_org.core.board.loop.board_loop.out_of_credit import CreditWatch
from dev_org.entries.commands.work import engine_lanes_wiring
from dev_org.entries.commands.work.engine_lanes_wiring import Assignments, WiredLanes
from dev_org.model.board.board import BoardIssue
from dev_org.service import settings
from dev_org.service.delivery import engine_facts

if TYPE_CHECKING:
    import pathlib

CLAUDE = "claude-code"
OTHER = "opencode"


def _issue(*labels: str) -> BoardIssue:
    return BoardIssue(external_id="7", title="issue 7", labels=frozenset({"prio:2", *labels}), body="")


@pytest.fixture(autouse=True)
def _operator_config(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    monkeypatch.setattr(settings, "project_settings", lambda: {"engine": OTHER})
    monkeypatch.setattr(
        settings, "claude_code_settings", lambda: {"simple_model": "haiku", "attempts_per_day": 9}
    )
    monkeypatch.setattr(engine_facts, "engine_attempts_ledger", lambda: tmp_path / "engine-attempts.jsonl")


def _start(lanes: EngineLanes, issue: BoardIssue) -> tuple[argparse.Namespace, list[dict[str, object]]]:
    """Start ``issue`` on the lane it gets, the way the loop does, and keep the traced choice."""
    events: list[dict[str, object]] = []
    wired = WiredLanes(lanes, Assignments())
    engine = lanes.lane_for(issue, [])
    assert engine is not None
    args = wired.args_for(argparse.Namespace(engine=None), issue)
    chosen = engine_lanes_wiring.lane_args(args, issue, engine, lambda _name, data: events.append(data))
    return chosen, events


def test_zero_lanes_for_the_other_engine_starts_an_unlabelled_issue_on_haiku() -> None:
    lanes = EngineLanes(counts={CLAUDE: 2}, engine_for=lambda _issue: None)
    chosen, events = _start(lanes, _issue())
    assert (chosen.engine, chosen.claude_model) == (CLAUDE, "haiku")
    assert "has no lanes in the operator config" in str(events[0]["why"])
    assert "simple model haiku" in str(events[0]["why"])


def test_the_other_engine_closed_for_credit_starts_an_unlabelled_issue_on_haiku() -> None:
    watch = CreditWatch(lambda _name, _data: None)
    watch.ended(OTHER, "the engine session failed: Internal error: insufficient credits")
    lanes = EngineLanes(counts={OTHER: 2, CLAUDE: 2}, engine_for=lambda _issue: None)
    chosen, events = _start(engine_lanes_wiring.with_credit(lanes, watch), _issue())
    assert (chosen.engine, chosen.claude_model) == (CLAUDE, "haiku")
    assert "out of credit" in str(events[0]["why"])


def test_a_model_label_still_wins_while_the_other_engine_is_away() -> None:
    lanes = EngineLanes(counts={CLAUDE: 2}, engine_for=lambda _issue: None)
    chosen, _events = _start(lanes, _issue("model:sonnet"))
    assert chosen.claude_model == "sonnet"


def test_with_the_other_engine_back_an_unlabelled_issue_goes_to_it_again() -> None:
    watch = CreditWatch(lambda _name, _data: None)
    lanes = engine_lanes_wiring.with_credit(
        EngineLanes(counts={OTHER: 2, CLAUDE: 2}, engine_for=lambda _i: None), watch
    )
    chosen, events = _start(lanes, _issue())
    assert chosen.engine == OTHER
    assert getattr(chosen, "claude_model", None) is None
    assert events[0]["why"] == f"a free {OTHER} lane"
