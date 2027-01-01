"""Line two of a running issue in ``dev-org status`` comes from a table (issue #2548).

Each state word is written by its own small function, and the five running
facts (lane, agent, node, model, pull request) travel as one record, so the
function that picks the line stays under the complexity limit of epic #1608
while every line reads as it did before.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from dev_org.adapters.agents.quality_python import PythonAdapter, complexity
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.entries.cli import cli_view
from dev_org.entries.commands.status import render
from dev_org.entries.commands.status.gather import ATTEMPT_BUDGET
from dev_org.entries.commands.status.render import _in_flight_line, _where_suffix

RENDER = pathlib.Path(render.__file__)
BASE = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
NOW = BASE + timedelta(minutes=3)
FACTS = render.RunningFacts(lane="a", agent="opencode", node="local", model="engy/m1", pr="41")


def _function(name: str) -> ast.FunctionDef:
    tree = ast.parse(RENDER.read_text(encoding="utf-8"))
    found = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == name]
    assert found, name
    return found[0]


def _line(state: str, attempt: Any, **kwargs: Any) -> str:
    return _in_flight_line(attempt, state, now=NOW, **kwargs)


def test_in_flight_line_stays_under_complexity_ten() -> None:
    """The line-two picker counts at most 10 and carries no switched-off lint limit."""
    func = _function("_in_flight_line")
    assert complexity(func) <= 10
    source = RENDER.read_text(encoding="utf-8").splitlines()
    head = source[func.lineno - 1 : func.body[0].lineno]
    assert not [text for text in head if "noqa" in text]


def test_each_state_line_reads_the_same() -> None:
    """Every state word prints the text it printed before the split."""
    running = SimpleNamespace(started_at=BASE, ended_at=None)
    ended = SimpleNamespace(started_at=BASE, ended_at=BASE + timedelta(minutes=1))
    budget = cli_view.limit(ATTEMPT_BUDGET.total_seconds())
    elapsed = cli_view.duration(180)
    where = "  lane a · opencode · local · engy/m1 · PR #41"
    assert _line("running", running, facts=FACTS) == f"running {elapsed} of {budget}{where}"
    assert _line("running", running) == f"running {elapsed} of {budget}"
    assert _line("quiet", running, facts=FACTS) == f"quiet, running {elapsed} of {budget}"
    waited = cli_view.age(120)
    assert _line("checking", ended) == f"checking {waited}: pull request open"
    assert _line("checking", running) == "checking: pull request open"
    assert _line("failed", ended) == "failed"
    assert _line("done", ended) == f"done: {cli_view.clock(ended.ended_at)}"
    assert _line("done", None) == "done"


def test_the_facts_by_name_still_read_as_the_record() -> None:
    """A caller naming the facts one by one gets the same line as one passing the record."""
    running = SimpleNamespace(started_at=BASE, ended_at=None)
    loose = _line("running", running, lane="a", agent="opencode", node="local", model="engy/m1", pr="41")
    assert loose == _line("running", running, facts=FACTS)


def test_a_partial_record_names_only_what_the_log_journals() -> None:
    """A fact the log does not journal is left out of the where-suffix."""
    facts = render.RunningFacts(agent="opencode", pr="7")
    assert _where_suffix(state="running", facts=facts) == "  opencode · PR #7"
    assert _where_suffix(state="quiet", facts=facts) == ""
    assert _where_suffix(state="running", facts=render.NO_FACTS) == ""


def test_the_status_module_no_longer_counts_line_two_over_ten() -> None:
    """The quality measure lists no render function of the status module over complexity ten."""
    doc = quality.measure(RENDER.parents[3], adapter=PythonAdapter())
    status = next(module for module in doc["modules"] if module["module"] == "entries.commands.status")
    named = [entry["function"] for entry in status["complex"]["over_10"]]
    assert not [name for name in named if name.startswith("entries/commands/status/render.py:")]
