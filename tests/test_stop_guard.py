"""The stop hook keeps a delivery going until its criteria are proven (issue #1145)."""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from typing import TYPE_CHECKING, Any, ClassVar, Self, cast

from dev_org.agents.brief import SESSION_GOAL_RULE
from dev_org.agents.claude_code import ClaudeCodeAdapter
from dev_org.agents.stop_guard import StopGuard, budget_seconds, criteria_numbers
from dev_org.state.models import Attempt, Task

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

MANDATE = """## Acceptance criteria

- [ ] 1. The first.
- [ ] 2. The second.
- [ ] 3. The third.
"""


class _Heads:
    """A head commit that moves only when a test says a commit was made."""

    def __init__(self) -> None:
        self.count = 0

    def commit(self) -> None:
        self.count += 1

    def __call__(self, _workspace: str) -> str:
        return f"sha{self.count}"


def _report(tmp_path: Path, criteria: dict[str, str]) -> None:
    folder = tmp_path / ".devorg"
    folder.mkdir(exist_ok=True)
    (folder / "report.json").write_text(
        json.dumps({"schema": "dev-org.engine-report.v1", "criteria": criteria})
    )


def _guard(tmp_path: Path, heads: _Heads, *, left: float) -> StopGuard:
    return StopGuard(
        workspace=str(tmp_path),
        criteria=criteria_numbers(MANDATE),
        deadline=time.monotonic() + left,
        head=heads,
    )


def _stop(guard: StopGuard) -> dict[str, object]:
    return dict(asyncio.run(guard.on_stop(cast("Any", {"hook_event_name": "Stop"}), None, {"signal": None})))


def test_a_stop_with_two_of_three_criteria_open_and_time_left_is_blocked(tmp_path: Path) -> None:
    heads = _Heads()
    guard = _guard(tmp_path, heads, left=20 * 60)
    _report(tmp_path, {"1": "tests/test_a.py::test_one"})
    heads.commit()
    output = _stop(guard)
    assert output["decision"] == "block"
    reason = str(output["reason"])
    assert "criteria 2, 3" in reason
    assert "19 minutes are left" in reason


def test_a_stop_without_any_report_counts_every_criterion_open(tmp_path: Path) -> None:
    heads = _Heads()
    guard = _guard(tmp_path, heads, left=20 * 60)
    heads.commit()
    assert "criteria 1, 2, 3" in str(_stop(guard)["reason"])


def test_a_stop_with_every_criterion_proven_is_allowed(tmp_path: Path) -> None:
    heads = _Heads()
    guard = _guard(tmp_path, heads, left=20 * 60)
    _report(tmp_path, {"1": "t.py::a", "2": "t.py::b", "3": "t.py::c"})
    heads.commit()
    assert _stop(guard) == {}


def test_a_stop_with_under_five_minutes_left_is_allowed(tmp_path: Path) -> None:
    heads = _Heads()
    guard = _guard(tmp_path, heads, left=4 * 60)
    heads.commit()
    assert _stop(guard) == {}


def test_a_second_stop_with_no_new_commit_is_allowed(tmp_path: Path) -> None:
    heads = _Heads()
    guard = _guard(tmp_path, heads, left=20 * 60)
    heads.commit()
    assert _stop(guard)["decision"] == "block"
    assert _stop(guard) == {}
    heads.commit()
    assert _stop(guard)["decision"] == "block"


def test_the_guard_reads_criteria_and_time_from_the_mandate_and_budget(tmp_path: Path) -> None:
    assert criteria_numbers(MANDATE) == ["1", "2", "3"]
    assert budget_seconds("1289s") == 1289.0
    assert budget_seconds("soon") is None
    guard = StopGuard.for_delivery(mandate=MANDATE, budget="soon", workspace=str(tmp_path), head=_Heads())
    assert guard.block_reason() is None
    assert list(guard.hooks()) == ["Stop"]


class _Client:
    """A stand-in SDK client that only records the options it was given."""

    seen: ClassVar[list[object]] = []

    def __init__(self, options: object) -> None:
        self.seen.append(options)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def query(self, prompt: str) -> None:
        del prompt

    async def receive_response(self) -> AsyncIterator[object]:
        nothing: list[object] = []
        for message in nothing:
            yield message


def test_the_claude_code_delivery_runs_with_the_stop_hook(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "x",
        ],
        check=True,
    )
    _report(tmp_path, {})
    adapter = ClaudeCodeAdapter(client_factory=_Client)
    task = Task(
        id="t-GH-1", organization_id="o", project_id="p", external_id="GH-1", title="T", priority="P2"
    )
    attempt = Attempt(id="a-1", task_id="t-GH-1")
    adapter.deliver_issue(task, attempt, MANDATE, "1289s", str(tmp_path))
    hooks = getattr(_Client.seen[-1], "hooks", None)
    assert hooks is not None
    assert list(hooks) == ["Stop"]
    assert adapter.stop_guard is not None
    assert adapter.stop_guard.criteria == ["1", "2", "3"]


def test_the_brief_asks_for_a_task_list_per_criterion_and_the_whole_issue() -> None:
    directive = ClaudeCodeAdapter().delivery_directive()
    assert SESSION_GOAL_RULE in directive
    assert "task list" in directive
    assert "one item per acceptance criterion" in directive
    assert "whole issue is the goal of this session" in directive
    assert "Commit each step yourself" in directive
