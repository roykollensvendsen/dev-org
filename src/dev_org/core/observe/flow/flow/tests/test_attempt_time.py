"""The attempt time limit reads the trace through a reader its caller hands in (issue #4998)."""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING

from dev_org.core.board.loop import limits
from dev_org.core.observe.flow.flow.diagnosis import DEFAULT_BUDGET_S, issue_durations
from dev_org.foundation.state.trace_records.trace import read_trace
from dev_org.service.delivery import attempt_time

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

SOURCE = pathlib.Path(attempt_time.__file__)
BASE = limits.parse_limits('[limits]\nattempt_time = "22m"\n')


def _ran_out(issue: int, seconds: int) -> list[Mapping[str, object]]:
    attempt = f"a-{seconds}"
    return [
        {"type": "attempt_started", "task_id": f"GH-{issue}", "attempt_id": attempt, "ts": 0.0},
        {"type": "attempt_finished", "task_id": f"GH-{issue}", "attempt_id": attempt, "ts": float(seconds)},
    ]


def test_attempt_time_imports_nothing_from_the_follow_package() -> None:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    imported = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    assert not [name for name in imported if name.startswith("dev_org.service.journal.follow")]


def test_injected_reader_gives_the_same_limit_as_before(tmp_path: pathlib.Path) -> None:
    rows = _ran_out(4998, 1500) + _ran_out(4998, 1600)
    trace = tmp_path / "follow.jsonl"
    seen: list[pathlib.Path] = []

    def reader(path: pathlib.Path) -> Sequence[Mapping[str, object]]:
        seen.append(path)
        return rows

    before = limits.attempt_time_for(BASE, issue_durations(rows, 4998), judged_s=DEFAULT_BUDGET_S)
    assert attempt_time.for_issue(BASE, trace, "GH-4998", read=reader) == before
    assert seen == [trace]


def test_the_real_reader_still_reads_an_absent_trace_as_no_history(tmp_path: pathlib.Path) -> None:
    absent = tmp_path / "absent.jsonl"
    assert attempt_time.for_issue(BASE, absent, "GH-4998", read=read_trace) == BASE.attempt_time_s
