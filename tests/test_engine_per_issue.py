"""The loop chooses the engine per issue, on evidence (t-GH-941).

The configured engine delivers every issue unless the operator's label or the
configured engine's own unfinished last attempt sends it to Claude Code, and
Claude Code's attempts per day stay within the settings' cap. Both engines are
stand-ins: the delivery is replaced by a function that records which engine
it was asked to run and returns the ending the test gives it.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents import engine_settings
from dev_org.entries.commands import work
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring, engine_choice, engine_facts
from dev_org.service.loop import service

if TYPE_CHECKING:
    import pathlib

TODAY = "2026-12-15"


class StandInEngines:
    """Both engines as stand-ins: each run records its engine and ends as told."""

    def __init__(self) -> None:
        self.runs: list[str] = []
        self.endings: dict[str, object] = {}

    def __call__(self, args: argparse.Namespace, *, external_id: str, _delivered: object) -> int:  # noqa: ARG002 - the runner's own signature
        self.runs.append(args.engine)
        ending = self.endings.get(args.engine, {"outcome": "complete", "pr": "1"})
        if isinstance(ending, dict):
            _delivered(ending)  # type: ignore[operator]
            return 0
        return int(ending)  # type: ignore[call-overload]


@pytest.fixture
def rig(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> tuple[StandInEngines, list[tuple[str, dict]]]:
    engines = StandInEngines()
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(delivery_wiring, "_run_delivery", engines)
    monkeypatch.setattr(engine_facts, "engine_attempts_ledger", lambda: tmp_path / "engine-attempts.jsonl")
    monkeypatch.setattr(settings, "project_settings", lambda: {"engine": "opencode"})
    monkeypatch.setattr(settings, "claude_code_settings", lambda: {"attempts_per_day": 2})
    return engines, events


def _deliver(events: list[tuple[str, dict]], number: str, labels: frozenset[str] = frozenset()) -> object:
    issue = service.BoardIssue(external_id=number, title=f"issue {number}", labels=labels)
    return work.deliver_on_chosen_engine(
        argparse.Namespace(engine=None, repo="local:test"),
        issue,
        on_event=lambda kind, payload: events.append((kind, payload)),
        today=TODAY,
    )


def _choices(events: list[tuple[str, dict]]) -> list[dict]:
    return [payload for kind, payload in events if kind == "loop.engine_chosen"]


def test_label_sends_issue_to_claude_code_and_others_keep_configured(rig) -> None:
    engines, events = rig
    _deliver(events, "10", frozenset({"engine:claude-code"}))
    _deliver(events, "11")
    assert engines.runs == ["claude-code", "opencode"]
    first, second = _choices(events)
    assert first["engine"] == "claude-code"
    assert "labelled engine:claude-code" in first["why"]
    assert second["engine"] == "opencode"
    assert "configured engine" in second["why"]


@pytest.mark.parametrize(
    ("outcome", "said"),
    [("partial", "ran out of time"), ("failed", "left criteria unmet")],
)
def test_unfinished_attempt_with_configured_engine_goes_to_claude_code(rig, outcome: str, said: str) -> None:
    engines, events = rig
    engines.endings["opencode"] = {"outcome": outcome, "pr": "5", "draft": True}
    _deliver(events, "20")
    _deliver(events, "20")
    assert engines.runs == ["opencode", "claude-code"]
    assert said in _choices(events)[-1]["why"]


def test_shared_fault_does_not_count(rig) -> None:
    engines, events = rig
    # A refusal before the engine started (an exit code, no result) is a
    # fault shared with other deliveries: the issue stays on the configured engine.
    engines.endings["opencode"] = 1
    _deliver(events, "30")
    _deliver(events, "30")
    assert engines.runs == ["opencode", "opencode"]


def test_shared_fault_after_unfinished_attempt_keeps_the_evidence(rig) -> None:
    engines, events = rig
    engines.endings["opencode"] = {"outcome": "partial", "pr": "6"}
    _deliver(events, "31")
    engines.endings["claude-code"] = 1
    _deliver(events, "31")
    _deliver(events, "31")
    assert engines.runs == ["opencode", "claude-code", "claude-code"]


def test_claude_code_cap_per_day_falls_back_to_configured_engine(rig) -> None:
    engines, events = rig
    label = frozenset({"engine:claude-code"})
    _deliver(events, "40", label)
    _deliver(events, "41", label)
    _deliver(events, "42", label)
    assert engines.runs == ["claude-code", "claude-code", "opencode"]
    last = _choices(events)[-1]
    assert last["engine"] == "opencode"
    assert "at its cap of 2 attempts today" in last["why"]


def test_cap_counts_only_today(rig, tmp_path: pathlib.Path) -> None:
    engines, events = rig
    ledger = tmp_path / "engine-attempts.jsonl"
    for number in ("50", "51"):
        engine_settings.record_engine_attempt(
            ledger, issue=number, engine="claude-code", outcome="complete", day="2026-12-14"
        )
    _deliver(events, "52", frozenset({"engine:claude-code"}))
    assert engines.runs == ["claude-code"]


def test_choose_engine_without_evidence_keeps_configured() -> None:
    choice = engine_choice.choose_engine(
        labels=(), configured="opencode", attempts=(), claude_today=0, claude_cap=3
    )
    assert choice.engine == "opencode"


def test_claude_code_unfinished_does_not_loop_back_to_itself() -> None:
    attempts = [{"engine": "claude-code", "outcome": "partial"}]
    choice = engine_choice.choose_engine(
        labels=(), configured="opencode", attempts=attempts, claude_today=0, claude_cap=3
    )
    assert choice.engine == "opencode"
