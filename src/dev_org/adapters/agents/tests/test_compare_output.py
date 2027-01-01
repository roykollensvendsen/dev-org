"""The text ``dev-org compare`` prints, pinned word for word (issue #2768)."""

from __future__ import annotations

import argparse
import ast
import inspect
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.entries.cli import durable_store
from dev_org.entries.commands import compare as compare_module
from dev_org.entries.commands.compare import compare

if TYPE_CHECKING:
    from collections.abc import Callable

    Printed = Callable[[list[dict[str, object]], str], str]

KNOWN: dict[str, object] = {
    "agent_id": "ada",
    "roles": ["builder", "reviewer"],
    "volume": 7,
    "by_priority": {"P0": 1, "P1": 2, "P2": 4},
    "wait_seconds": 12.5,
    "files_per_issue": 3.0,
    "completed": 5,
    "failed_or_interrupted": 2,
    "basis": "what was counted",
}
UNKNOWN: dict[str, object] = {**KNOWN, "wait_seconds": None, "files_per_issue": None}

COLUMNS = {
    "volume": "volume=7",
    "priority": "P0=1 P1=2 P2=4",
    "wait": "wait=12.5s",
    "complexity": "files/issue=3.0",
    "quality": "done=5 fail/interrupt=2",
}


@pytest.fixture
def printed(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Printed:
    """Run the command itself on the given rows and return what it printed."""

    def run(rows: list[dict[str, object]], hide: str) -> str:
        class View:
            def __init__(self, store: object) -> None:
                self.store = store

            def compare(self) -> list[dict[str, object]]:
                return rows

        monkeypatch.setattr(durable_store, "open_store", lambda **_: object())
        monkeypatch.setattr(compare_module, "WorkView", View)
        assert compare(argparse.Namespace(hide=hide, json=False)) == 0
        return capsys.readouterr().out

    return run


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        pytest.param([], "dev-org compare: no actors recorded yet.\n", id="no-workers"),
        pytest.param(
            [KNOWN],
            "dev-org compare: 1 actor(s)\n"
            "  agent=ada | roles=builder,reviewer | volume=7 | P0=1 P1=2 P2=4 | wait=12.5s"
            " | files/issue=3.0 | done=5 fail/interrupt=2\n"
            "  basis: what was counted\n",
            id="every-column",
        ),
        pytest.param(
            [UNKNOWN],
            "dev-org compare: 1 actor(s)\n"
            "  agent=ada | roles=builder,reviewer | volume=7 | P0=1 P1=2 P2=4 | wait=unknown"
            " | files/issue=unknown | done=5 fail/interrupt=2\n"
            "  basis: what was counted\n",
            id="unknown-wait-and-files",
        ),
    ],
)
def test_the_printed_text_is_pinned(printed: Printed, rows: list[dict[str, object]], expected: str) -> None:
    assert printed(rows, "") == expected


@pytest.mark.parametrize("hidden", COLUMNS)
def test_hiding_a_column_removes_only_that_column(printed: Printed, hidden: str) -> None:
    kept = [text for name, text in COLUMNS.items() if name != hidden]
    line = " | ".join(["agent=ada", "roles=builder,reviewer", *kept])
    assert printed([KNOWN], hidden) == (
        f"dev-org compare: 1 actor(s) (hidden: {hidden})\n  {line}\n  basis: what was counted\n"
    )


def test_every_function_that_prints_the_comparison_stays_simple() -> None:
    tree = ast.parse(inspect.getsource(compare_module))
    measured = {node.name: complexity(node) for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert "_render_human" in measured
    assert {name: score for name, score in measured.items() if score > 10} == {}
