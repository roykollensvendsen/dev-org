"""Simple issues run Claude Code on a smaller model, and climb when it falls short (issue #5271).

Every Claude Code delivery ran on the account's default model, because the
adapter built its options without one. A ``model:haiku`` or ``model:sonnet``
label now picks the model, the ``[claude_code] simple_model`` setting takes
an issue the configured engine cannot, and an unfinished attempt on a small
model sends the next attempt one model up.
"""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING, Any

import pytest
from tests.test_board_loop import issue

from dev_org.adapters.agents import registry
from dev_org.adapters.agents.engine_settings import claude_simple_model, record_engine_attempt
from dev_org.adapters.agents.tests.test_claude_code_delivery import (
    FakeClaudeClient,
    _attempt,
    _commit_work,
    _result,
    _task,
    workspace,
)
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.engine_lanes import EngineLanes
from dev_org.entries.cli import engine_label
from dev_org.entries.commands.work import engine_lanes_wiring
from dev_org.model.board.board import BoardIssue
from dev_org.service import settings
from dev_org.service.delivery import engine_choice, engine_facts
from dev_org.service.delivery.attempts.run import asked_claude_model, start_model

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator

__all__ = ["workspace"]  # a fixture, imported for this file's tests

CLAUDE = "claude-code"
DAY = "2026-12-28"


@pytest.fixture
def double_engine() -> Iterator[str]:
    """A configured engine that stands in for the inexpensive one, registered for the test."""
    registry.register(registry.EngineSpec(name="double", build=lambda build: build))
    yield "double"
    registry.unregister("double")


def _loop_choice(ledger: pathlib.Path, labels: list[str], **extra: Any) -> engine_choice.EngineChoice:
    """The loop's choice for issue 7, read from ``ledger``, with Claude Code under its cap."""
    extra.setdefault("configured", "opencode")
    extra.setdefault("simple_model", "")
    return engine_choice.loop_engine_choice(
        issue="7", labels=labels, ledger=ledger, cap=10, today=DAY, **extra
    )


def _options_asked(model: str | None, where: pathlib.Path) -> Any:
    """The SDK options a Claude Code delivery built from ``model``, through the registry's builder."""
    seen: list[FakeClaudeClient] = []

    def factory(options: object) -> FakeClaudeClient:
        seen.append(FakeClaudeClient(options, results=[_result()], commit=lambda: _commit_work(where)))
        return seen[-1]

    spec = registry.lookup(CLAUDE)
    assert spec is not None
    adapter = spec.build(registry.EngineBuild(trace_path=where / "follow.jsonl", model=model))
    adapter.client_factory = factory
    adapter.deliver_issue(_task(), _attempt("t-GH-1"), "Fix it.", "1800s", str(where))
    return seen[0].options


def test_a_model_label_runs_the_claude_session_on_that_model(
    tmp_path: pathlib.Path, workspace: pathlib.Path
) -> None:
    """``model:haiku`` reaches the session start and the SDK options; no label keeps the default."""
    choice = _loop_choice(tmp_path / "ledger.jsonl", ["engine:claude-code", "model:haiku"])
    assert (choice.engine, choice.model) == (CLAUDE, "haiku")
    assert choice.why.endswith("on haiku")
    lane_args = argparse.Namespace(engine=choice.engine, claude_model=choice.model)
    assert asked_claude_model(lane_args) == "haiku"  # the model session.started names
    assert _options_asked(asked_claude_model(lane_args), workspace).model == "haiku"
    plain = _loop_choice(tmp_path / "ledger.jsonl", ["engine:claude-code"])
    assert plain.model == ""
    assert _options_asked(asked_claude_model(argparse.Namespace()), workspace).model is None


def test_simple_model_takes_an_issue_the_configured_engine_cannot(
    tmp_path: pathlib.Path, double_engine: str
) -> None:
    """With no lane free on the double engine, Claude Code takes the issue on the simple model."""
    ledger = tmp_path / "ledger.jsonl"
    choice = _loop_choice(
        ledger, [], configured=double_engine, unavailable="has no lane free", simple_model="haiku"
    )
    assert (choice.engine, choice.model) == (CLAUDE, "haiku")
    assert f"{double_engine} has no lane free" in choice.why
    assert "simple model haiku" in choice.why
    assert _loop_choice(ledger, [], configured=double_engine, simple_model="haiku").engine == double_engine
    assert (
        _loop_choice(ledger, [], configured=double_engine, unavailable="is out of credit").engine
        == double_engine
    )
    assert claude_simple_model({"simple_model": " haiku "}) == "haiku"
    assert claude_simple_model({}) == ""


def test_the_simple_model_waits_for_claude_codes_daily_cap(double_engine: str) -> None:
    """At Claude Code's cap the double engine keeps the issue, whatever the fallback says."""
    capped = engine_choice.choose_with_fallback(
        labels=[],
        configured=double_engine,
        attempts=[],
        claude=(3, 3),
        fallback=engine_choice.SimpleFallback("is out of credit", "haiku"),
    )
    assert capped.engine == double_engine
    assert "at its cap" in capped.why


def test_an_unfinished_small_model_attempt_climbs_one_model(tmp_path: pathlib.Path) -> None:
    """Haiku unfinished runs Sonnet next, Sonnet unfinished the default model; a fault counts for nothing."""
    ledger, labels = tmp_path / "ledger.jsonl", ["engine:claude-code", "model:haiku"]
    record_engine_attempt(ledger, issue="7", engine=CLAUDE, outcome="fault", day=DAY, model="haiku")
    assert _loop_choice(ledger, labels).model == "haiku"
    lane = argparse.Namespace(claude_model="haiku")
    record_engine_attempt(
        ledger, issue="7", engine=CLAUDE, outcome="partial", **engine_choice.ledger_fields(lane, DAY)
    )
    assert _loop_choice(ledger, labels).model == "sonnet"
    record_engine_attempt(ledger, issue="7", engine=CLAUDE, outcome="failed", day=DAY, model="sonnet")
    assert _loop_choice(ledger, labels).model == ""


@pytest.fixture
def lane_ledger(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> pathlib.Path:
    """The engine ledger the lane wiring reads, in a folder of its own, with OpenCode configured."""
    ledger = tmp_path / "engine-attempts.jsonl"
    monkeypatch.setattr(settings, "project_settings", lambda: {"engine": "opencode"})
    monkeypatch.setattr(engine_facts, "engine_attempts_ledger", lambda: ledger)
    return ledger


def _pinned_lanes() -> EngineLanes:
    """Claude Code and OpenCode lanes, an ``engine:claude-code`` label pinning the issue to Claude Code."""
    return EngineLanes(counts={CLAUDE: 2, "opencode": 2}, engine_for=engine_label.pinned_engine)


def _lane_model(labels: tuple[str, ...]) -> str | None:
    """The model issue 7 runs on once it takes the Claude Code lane its engine label pins it to."""
    issue = BoardIssue(external_id="7", title="issue 7", labels=frozenset(labels), body="")
    chosen = engine_lanes_wiring.lane_args(argparse.Namespace(), issue, CLAUDE, lambda _k, _p: None)
    assert chosen.engine == CLAUDE
    return getattr(chosen, "claude_model", None)


def test_an_engine_label_keeps_the_model_label_on_its_lane(lane_ledger: pathlib.Path) -> None:
    """``engine:claude-code`` with ``model:sonnet`` runs on Sonnet; without it, the default (issue #5859)."""
    assert _lane_model(("engine:claude-code", "model:sonnet")) == "sonnet"
    assert _lane_model(("engine:claude-code",)) is None
    record_engine_attempt(lane_ledger, issue="7", engine=CLAUDE, outcome="partial", day=DAY, model="sonnet")
    assert _lane_model(("engine:claude-code", "model:sonnet")) is None  # lifted to the default model


@pytest.mark.usefixtures("lane_ledger")
def test_the_pick_names_the_model_its_lane_runs() -> None:
    """The loop's ``loop.picked`` names the model, so a model trial reads from the journal (issue #5859)."""
    board = [issue("7", labels=("prio:1", "engine:claude-code", "model:sonnet"), body="")]
    events: list[tuple[str, dict[str, object]]] = []
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda _chosen: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
        max_concurrent=4,
        engine_lanes=engine_lanes_wiring.with_models(_pinned_lanes(), argparse.Namespace()),
    )
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    picked = [payload for kind, payload in events if kind == "loop.picked"]
    assert [(p["external_id"], p["model"]) for p in picked] == [("7", "sonnet")]


def _settings(folder: pathlib.Path, name: str, model: str) -> None:
    """A Claude Code settings file in ``folder``'s ``.claude`` naming ``model``."""
    (folder / ".claude").mkdir(parents=True, exist_ok=True)
    (folder / ".claude" / name).write_text(json.dumps({"model": model}), encoding="utf-8")


def test_the_session_start_names_the_model_claude_codes_settings_set(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no model asked, the start names the settings' model, the local file winning (issue #6905)."""
    home, where = tmp_path / "home", tmp_path / "workspace"
    monkeypatch.setenv("HOME", str(home))
    spec = registry.lookup(CLAUDE)
    assert spec is not None
    adapter = spec.build(registry.EngineBuild(trace_path=tmp_path / "follow.jsonl", model=None))
    assert start_model("", adapter, where) == ""  # no settings anywhere: the start says unknown
    _settings(home, "settings.json", "opus")
    assert start_model("", adapter, where) == "opus"
    _settings(where, "settings.json", "sonnet")
    _settings(where, "settings.local.json", "claude-opus-5-5")
    assert start_model(None, adapter, where) == "claude-opus-5-5"
    assert start_model("haiku", adapter, where) == "haiku"  # an asked model comes first
    assert start_model("", object(), where) == ""  # an engine that cannot say names none
