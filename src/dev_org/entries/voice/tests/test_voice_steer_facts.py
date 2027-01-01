"""The facts a steer answer reads out of a snapshot, tested without the service."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from dev_org.entries.voice.steer_facts import _find, _first_need, _ready

VOICE = Path(__file__).resolve().parents[5] / "src" / "dev_org" / "entries" / "voice"


def _waiting(number: int, since: str | None, kind: str = "question") -> dict[str, Any]:
    """An issue that waits on the operator since the given time."""
    return {"issue": number, "state": "waiting", "needs": {"kind": kind, "since": since}}


def _numbers(issues: list[dict[str, Any]]) -> list[int]:
    """The issue numbers, in the order given."""
    return [issue["issue"] for issue in issues]


def test_the_reading_functions_stand_apart_from_the_steer_tools() -> None:
    """The facts never import the tools, and the tools define no fact of their own."""
    facts = ast.parse((VOICE / "steer_facts.py").read_text(encoding="utf-8"))
    imports = [ast.unparse(node) for node in ast.walk(facts) if isinstance(node, ast.Import | ast.ImportFrom)]
    assert sorted(imports) == [
        "from __future__ import annotations",
        "from datetime import UTC, datetime",
        "from dev_org.entries.voice.say import parse_time",
        "from typing import Any",
    ]

    text = (VOICE / "steer.py").read_text(encoding="utf-8")
    fact_names = {node.name for node in facts.body if isinstance(node, ast.FunctionDef)}
    tool_names = {node.name for node in ast.parse(text).body if isinstance(node, ast.FunctionDef)}
    assert {"_iso", "_candidates"} <= fact_names
    assert not fact_names & tool_names
    assert len(text.splitlines()) < 580


def test_the_oldest_need_comes_first() -> None:
    """The oldest need wins over board order, and one without a time comes last."""
    undated = _waiting(3, None)
    newer = _waiting(5, "2026-12-02T08:00:00Z")
    older = _waiting(9, "2026-12-01T08:00:00Z", kind="approval")
    epic = {**_waiting(1, "2026-11-01T08:00:00Z"), "state": "epic"}

    first = _first_need({"issues": [epic, undated, newer, older]})
    assert first is not None
    assert (first["issue"], first["kind"]) == (9, "approval")

    dated = _first_need({"issues": [undated, newer]})
    assert dated is not None
    assert dated["issue"] == 5
    assert _first_need({"issues": [epic]}) is None


def test_ready_issues_come_in_pick_order() -> None:
    """Priority first, then the lowest number; no priority comes last."""
    issues = [
        {"issue": 2, "state": "ready"},
        {"issue": 8, "state": "ready", "priority": 1},
        {"issue": 4, "state": "ready", "priority": 2},
        {"issue": 6, "state": "ready", "priority": 1},
        {"issue": 1, "state": "running", "priority": 0},
    ]
    assert _numbers(_ready({"issues": issues})) == [6, 8, 4, 2]


def test_an_epic_is_never_found_by_its_number() -> None:
    """The number of an epic finds nothing, while an ordinary issue is found."""
    issue = {"issue": 8, "state": "ready"}
    snapshot = {"issues": [{"issue": 7, "state": "epic"}, issue]}
    assert _find(snapshot, 7) is None
    assert _find(snapshot, 8) == issue
    assert _find(snapshot, None) is None
