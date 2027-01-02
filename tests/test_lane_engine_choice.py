"""The engine a board lane's issue runs on is chosen in the attempts' dispatch (issue #4932).

``choose_lane_engine`` moved from the work command into the attempts'
dispatch module, where the rest of the engine dispatch lives. These tests
call it directly: the arguments it returns carry the chosen engine, the
caller's arguments stay as they were, and one ``loop.engine_chosen`` event
names the issue, the engine and why it was chosen.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents import engine_settings
from dev_org.entries.commands import work
from dev_org.entries.commands.work import engine_lanes_wiring
from dev_org.service import settings
from dev_org.service.delivery import engine_facts
from dev_org.service.delivery.attempts import dispatch
from dev_org.service.loop import service

if TYPE_CHECKING:
    import pathlib

TODAY = "2026-12-15"
LABEL = frozenset({"engine:claude-code"})


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> pathlib.Path:
    """An empty engine ledger, OpenCode as the configured engine, and a Claude Code cap of one."""
    path = tmp_path / "engine-attempts.jsonl"
    monkeypatch.setattr(engine_facts, "engine_attempts_ledger", lambda: path)
    monkeypatch.setattr(settings, "project_settings", lambda: {"engine": "opencode"})
    monkeypatch.setattr(settings, "claude_code_settings", lambda: {"attempts_per_day": 1})
    return path


def _choose(
    args: argparse.Namespace, labels: frozenset[str]
) -> tuple[argparse.Namespace, list[tuple[str, dict[str, object]]]]:
    events: list[tuple[str, dict[str, object]]] = []
    issue = service.BoardIssue(external_id="70", title="issue 70", labels=labels)
    chosen = dispatch.choose_lane_engine(
        args, issue, on_event=lambda kind, payload: events.append((kind, payload)), today=TODAY
    )
    return chosen, events


def test_the_work_command_uses_the_dispatch_choice() -> None:
    """The lane wiring hands the work command the dispatch's choice, so work imports no dispatch (issue #6936)."""
    assert vars(engine_lanes_wiring)["choose_lane_engine"] is dispatch.choose_lane_engine
    assert "choose_lane_engine" not in vars(work)


def test_the_returned_arguments_carry_the_engine_and_the_callers_stay(ledger: pathlib.Path) -> None:
    assert not ledger.exists()
    args = argparse.Namespace(engine=None, repo="local:test")
    chosen, events = _choose(args, LABEL)
    assert chosen.engine == "claude-code"
    assert chosen.repo == "local:test"
    assert vars(args) == {"engine": None, "repo": "local:test"}
    assert events == [
        (
            "loop.engine_chosen",
            {"external_id": "70", "title": "issue 70", "engine": "claude-code", "why": events[0][1]["why"]},
        )
    ]
    assert "labelled engine:claude-code" in str(events[0][1]["why"])


def test_the_daily_cap_sends_the_issue_back_with_one_event(ledger: pathlib.Path) -> None:
    engine_settings.record_engine_attempt(
        ledger, issue="69", engine="claude-code", outcome="complete", day=TODAY
    )
    args = argparse.Namespace(engine=None, repo="local:test")
    chosen, events = _choose(args, LABEL)
    assert chosen.engine == "opencode"
    assert args.engine is None
    assert [kind for kind, _ in events] == ["loop.engine_chosen"]
    payload = events[0][1]
    assert (payload["external_id"], payload["engine"]) == ("70", "opencode")
    assert "at its cap of 1 attempts today" in str(payload["why"])
