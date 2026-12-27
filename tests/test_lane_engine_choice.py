"""A lane's engine is chosen in the attempts dispatch (issue #4932).

``choose_lane_engine`` gives back a copy of the arguments carrying the chosen
engine, leaves the caller's own arguments as they were, and traces exactly one
``loop.engine_chosen`` naming the issue, the engine and why. The settings and
the engine ledger are stand-ins kept in the test's own folder.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

import pytest

from dev_org import engine_facts, settings
from dev_org.attempts import dispatch
from dev_org.core.board import BoardIssue

if TYPE_CHECKING:
    import pathlib

TODAY = "2026-12-15"
CLAUDE = frozenset({"engine:claude-code"})


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> pathlib.Path:
    path = tmp_path / "engine-attempts.jsonl"
    monkeypatch.setattr(engine_facts, "engine_attempts_ledger", lambda: path)
    monkeypatch.setattr(settings, "project_settings", lambda: {"engine": "opencode"})
    monkeypatch.setattr(settings, "claude_code_settings", lambda: {"attempts_per_day": 1})
    return path


type Events = list[tuple[str, dict[str, object]]]


def _choose(number: str, labels: frozenset[str]) -> tuple[argparse.Namespace, argparse.Namespace, Events]:
    events: Events = []
    given = argparse.Namespace(engine=None, repo="local:test")
    issue = BoardIssue(external_id=number, title=f"issue {number}", labels=labels)
    chosen = dispatch.choose_lane_engine(
        given, issue, on_event=lambda kind, payload: events.append((kind, payload)), today=TODAY
    )
    return given, chosen, events


@pytest.mark.usefixtures("ledger")
def test_chosen_engine_rides_on_a_copy_and_is_traced_once() -> None:
    given, chosen, events = _choose("10", CLAUDE)
    assert chosen.engine == "claude-code"
    assert chosen.repo == "local:test"
    assert given.engine is None
    assert len(events) == 1
    kind, payload = events[0]
    assert kind == "loop.engine_chosen"
    assert payload["external_id"] == "10"
    assert payload["engine"] == "claude-code"
    assert "labelled engine:claude-code" in str(payload["why"])


def test_daily_cap_sends_the_issue_back_to_the_configured_engine(ledger: pathlib.Path) -> None:
    engine_facts.record_engine_attempt(
        ledger, issue="20", engine="claude-code", outcome="complete", day=TODAY
    )
    given, chosen, events = _choose("21", CLAUDE)
    assert chosen.engine == "opencode"
    assert given.engine is None
    assert [kind for kind, _ in events] == ["loop.engine_chosen"]
    payload = events[0][1]
    assert payload["external_id"] == "21"
    assert payload["engine"] == "opencode"
    assert "at its cap of 1 attempts today" in str(payload["why"])
