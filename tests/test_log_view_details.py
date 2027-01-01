"""The log view prints a record's detail lines in small steps (issue #2571).

The detail lines of one record of every kind are pinned to what the log
view printed before the split, and every function that picks them stays
at complexity 10 or under, as the quality measure of epic #1608 counts it.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.observe.log.log import LogRecord
from dev_org.core.observe.views.views import log_view
from dev_org.core.observe.views.views.log_view import _details

SOURCE = pathlib.Path(log_view.__file__)
USED = {"engine_s": 75, "tokens": 1200, "money": None}
PRINTERS = (
    "_details",
    "_used_details",
    "_used_detail_line",
    "_before_closing_details",
    "_usage_details",
    "_plain_details",
    "_mark_claimed_used",
    "_claims_used",
)

KINDS = {
    "attempt end with a claimed used report": (
        {
            "event_type": "delivery.finished",
            "payload": {"used": USED},
            "claimed": ["used"],
            "details": ["changed: 2 files", "used: stale", "kept: branch", "next: dev-org show 7"],
        },
        [
            "changed: 2 files",
            "used: 1m 15s, 1k tokens, money unknown (claimed)",
            "kept: branch",
            "next: dev-org show 7",
        ],
    ),
    "closed with a used report": (
        {"event_type": "issue.closed", "payload": {"used": USED}, "details": ["merged: PR #8"]},
        ["merged: PR #8", "used: 1m 15s, 1k tokens, money unknown"],
    ),
    "attempt end without a used report": (
        {
            "event_type": "delivery.finished",
            "payload": {"used": None},
            "claimed": ["used"],
            "details": ["used: 1m", "next: x"],
        },
        ["used: 1m", "next: x"],
    ),
    "session usage": (
        {
            "event_type": "session.usage",
            "payload": {"tokens": 300, "engine_s": 10},
            "details": ["usage: old", "model: m"],
        },
        ["model: m", "usage: unknown (claimed)"],
    ),
    "other event with a claimed used line": (
        {
            "event_type": "delivery.started",
            "payload": {"used": {"tokens": 5}},
            "claimed": ["used"],
            "details": ["used: 5 tokens", "used: 5 tokens (claimed)", "branch: b"],
        },
        ["used: 5 tokens (claimed)", "used: 5 tokens (claimed)", "branch: b"],
    ),
    "other event without a claim": (
        {"event_type": "delivery.started", "payload": {}, "details": ["used: 5 tokens", "branch: b"]},
        ["used: 5 tokens", "branch: b"],
    ),
}


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_each_kind_of_record_prints_the_same_details_as_before(kind: str) -> None:
    """One record of every kind prints the detail lines the old function printed."""
    data, expected = KINDS[kind]
    assert _details(LogRecord.from_dict(data)) == expected


def _functions() -> dict[str, ast.FunctionDef]:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    return {node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}


def test_no_detail_printer_is_over_ten() -> None:
    """The detail picker and every printer it calls count at most 10."""
    functions = _functions()
    over = {name: complexity(functions[name]) for name in PRINTERS if complexity(functions[name]) > 10}
    assert over == {}


def _argument_count(function: ast.FunctionDef) -> int:
    arguments = function.args
    return len(arguments.posonlyargs) + len(arguments.args) + len(arguments.kwonlyargs)


def test_the_three_renderers_take_at_most_five_arguments_without_a_noqa() -> None:
    """The page, its opening lines and one event's lines each take an input object (issue #4128)."""
    functions = _functions()
    counts = {name: _argument_count(functions[name]) for name in ("render", "_opening_lines", "event_lines")}
    assert max(counts.values()) <= 5, counts
    assert "PLR0913" not in SOURCE.read_text(encoding="utf-8")


def test_no_view_switches_off_the_limit_on_arguments() -> None:
    """The views' module holds no too-many-arguments noqa, so its count stays down (issue #4128)."""
    texts = {path.name: path.read_text(encoding="utf-8") for path in SOURCE.parent.glob("*.py")}
    assert [name for name, text in texts.items() if "PLR0913" in text] == []
