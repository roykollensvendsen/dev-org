"""Every way the choice of an engine can end, with its exact reason (issue #2741)."""

from __future__ import annotations

import ast
import pathlib
from dataclasses import dataclass

import pytest

from dev_org.adapters.agents import registry
from dev_org.adapters.agents.quality_python import complexity
from dev_org.service.delivery import engine_choice

_PARTIAL = {"engine": "opencode", "outcome": "partial"}
_FAILED = {"engine": "opencode", "outcome": "failed"}
_COMPLETE = {"engine": "opencode", "outcome": "complete"}
_FAULT = {"engine": "opencode", "outcome": "fault"}
_CAPPED_PARTIAL = {"engine": "claude-code", "outcome": "partial"}

_NOTHING_ASKS = "opencode is the configured engine and nothing asks for another"
_OUT_OF_TIME = "the last opencode attempt ran out of time"
_LABELLED = "the issue is labelled engine:claude-code"


@dataclass(frozen=True)
class Case:
    """One issue's facts, and the engine and reason they must lead to."""

    engine: str
    why: str
    labels: tuple[str, ...] = ()
    configured: str = "opencode"
    attempts: tuple[dict[str, str], ...] = ()
    claude_today: int = 0


_CASES = {
    "the capped engine is configured": Case(
        "claude-code",
        "claude-code is the configured engine",
        configured="claude-code",
        claude_today=9,
    ),
    "the label": Case("claude-code", _LABELLED, labels=("type:slice", "engine:claude-code")),
    "the label comes before the evidence": Case(
        "claude-code", _LABELLED, labels=("engine:claude-code",), attempts=(_PARTIAL,)
    ),
    "the last attempt ran out of time": Case("claude-code", _OUT_OF_TIME, attempts=(_COMPLETE, _PARTIAL)),
    "the last attempt left criteria unmet": Case(
        "claude-code", "the last opencode attempt left criteria unmet", attempts=(_FAILED,)
    ),
    "a shared fault is skipped": Case("claude-code", _OUT_OF_TIME, attempts=(_PARTIAL, _FAULT)),
    "only a shared fault": Case("opencode", _NOTHING_ASKS, attempts=(_FAULT,)),
    "no attempts": Case("opencode", _NOTHING_ASKS),
    "the last attempt was complete": Case("opencode", _NOTHING_ASKS, attempts=(_PARTIAL, _COMPLETE)),
    "the last attempt was the capped engine's": Case(
        "opencode", _NOTHING_ASKS, attempts=(_PARTIAL, _CAPPED_PARTIAL)
    ),
    "one below the daily limit": Case(
        "claude-code", _LABELLED, labels=("engine:claude-code",), claude_today=1
    ),
    "the daily limit is reached by a labelled issue": Case(
        "opencode",
        f"{_LABELLED}, but claude-code is at its cap of 2 attempts today, so opencode runs",
        labels=("engine:claude-code",),
        claude_today=2,
    ),
    "the daily limit is reached after an unfinished attempt": Case(
        "opencode",
        f"{_OUT_OF_TIME}, but claude-code is at its cap of 2 attempts today, so opencode runs",
        attempts=(_PARTIAL,),
        claude_today=2,
    ),
    "no capped engine is declared": Case(
        "opencode",
        "opencode is the configured engine and no other is declared",
        labels=("engine:claude-code",),
        attempts=(_PARTIAL,),
    ),
}


@pytest.mark.parametrize("name", _CASES)
def test_each_ending_gives_its_engine_and_exact_reason(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    case = _CASES[name]
    if name == "no capped engine is declared":
        monkeypatch.setattr(registry, "capped_engine", lambda: None)
    choice = engine_choice.choose_engine(
        labels=case.labels,
        configured=case.configured,
        attempts=case.attempts,
        claude_today=case.claude_today,
        claude_cap=2,
    )
    assert choice == engine_choice.EngineChoice(case.engine, case.why)


def test_no_function_here_passes_complexity_ten() -> None:
    """Reading the evidence and choosing stay apart, each simple enough to read."""
    tree = ast.parse(pathlib.Path(engine_choice.__file__).read_text(encoding="utf-8"))
    found = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert "choose_engine" in found
    assert {name: score for name, score in found.items() if score > 10} == {}
