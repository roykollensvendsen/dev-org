"""The stop hook keeps a delivery going until its criteria are proven (issue #1145)."""

from __future__ import annotations

import asyncio
import json
import pathlib
import subprocess
import time
from typing import TYPE_CHECKING, Any, ClassVar, Self, cast

from dev_org.agents.brief import SESSION_GOAL_RULE
from dev_org.agents.claude_code import ClaudeCodeAdapter
from dev_org.agents.stop_guard import StopGuard, budget_seconds, criteria_numbers, proven
from dev_org.state.models import Attempt, Task

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

MANDATE = """## Acceptance criteria

- [ ] 1. The first.
- [ ] 2. The second.
- [ ] 3. The third.
"""

#: Evidence for every criterion of :data:`MANDATE`, as a delivery reports it.
PROOF = {
    "1": "tests/test_x.py::test_one",
    "2": "tests/test_x.py::test_two",
    "3": "tests/test_x.py::test_three",
}


class _Heads:
    """A head commit that moves only when a test says a commit was made."""

    def __init__(self) -> None:
        self.count = 0

    def commit(self) -> None:
        self.count += 1

    def __call__(self, _workspace: str) -> str:
        return f"sha{self.count}"


def _report(tmp_path: Path, criteria: dict[str, str]) -> None:
    """Write a report whose ``path::test`` evidence is backed by real test files."""
    for evidence in criteria.values():
        path, _, name = evidence.partition("::")
        test_file = tmp_path / path
        test_file.parent.mkdir(parents=True, exist_ok=True)
        old = test_file.read_text() if test_file.exists() else ""
        test_file.write_text(f"{old}def {name}() -> None:\n    pass\n")
    _claim(tmp_path, criteria)


def _claim(tmp_path: Path, criteria: dict[str, str]) -> None:
    """Write a report as given, whether or not the tests it names exist."""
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


def test_a_stop_seconds_after_the_start_with_no_commit_is_told_to_continue(tmp_path: Path) -> None:
    # Issue #1488: three attempts ended within 8 s of 22 minutes, before any commit.
    heads = _Heads()
    guard = _guard(tmp_path, heads, left=22 * 60)
    output = _stop(guard)
    assert output["decision"] == "block"
    assert "criteria 1, 2, 3" in str(output["reason"])
    assert _stop(guard) == {}  # told once and nothing moved: it may end


def test_a_repeated_stop_well_under_the_time_is_sent_on_a_bounded_number_of_times(tmp_path: Path) -> None:
    # Issue #1639: an attempt stopped twice with no commit at 8 of 22 minutes and ended a draft.
    heads = _Heads()
    guard = StopGuard(
        workspace=str(tmp_path),
        criteria=criteria_numbers(MANDATE),
        deadline=time.monotonic() + 14 * 60,
        head=heads,
        budget_s=22 * 60,
    )
    decisions = [_stop(guard).get("decision") for _ in range(5)]
    assert decisions == ["block", "block", "block", "block", None]  # once, then three repeats
    heads.commit()
    assert _stop(guard)["decision"] == "block"  # a new commit starts the count again


def test_a_repeated_stop_past_half_the_time_is_allowed(tmp_path: Path) -> None:
    heads = _Heads()
    guard = StopGuard(
        workspace=str(tmp_path),
        criteria=criteria_numbers(MANDATE),
        deadline=time.monotonic() + 10 * 60,
        head=heads,
        budget_s=22 * 60,
    )
    assert _stop(guard)["decision"] == "block"
    assert _stop(guard) == {}


class _StopsTwiceClient:
    """A session that stops twice with nothing to commit and proves its criteria only when sent on again."""

    workspace: ClassVar[str] = ""
    stops: ClassVar[list[dict[str, object]]] = []

    def __init__(self, options: object) -> None:
        self.options = options

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def query(self, prompt: str) -> None:
        del prompt

    async def receive_response(self) -> AsyncIterator[object]:
        stop = cast("Any", self.options).hooks["Stop"][0].hooks[0]
        while True:
            output = dict(await stop({"hook_event_name": "Stop"}, None, {"signal": None}))
            self.stops.append(output)
            if output.get("decision") != "block":
                break
            if len(self.stops) == 2:  # sent on a second time: it proves the existing work
                _report(pathlib.Path(self.workspace), PROOF)
        nothing: list[object] = []
        for message in nothing:
            yield message


def test_a_second_early_stop_with_no_commit_continues_instead_of_ending_as_a_draft(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    _StopsTwiceClient.workspace = str(tmp_path)
    _StopsTwiceClient.stops.clear()
    adapter = ClaudeCodeAdapter(client_factory=_StopsTwiceClient)
    task = Task(
        id="t-GH-1", organization_id="o", project_id="p", external_id="GH-1", title="T", priority="P2"
    )
    adapter.deliver_issue(task, Attempt(id="a-1", task_id="t-GH-1"), MANDATE, "1320s", str(tmp_path))
    assert [stop.get("decision") for stop in _StopsTwiceClient.stops] == ["block", "block", None]
    assert "no new commit" in str(_StopsTwiceClient.stops[1]["reason"])
    report = json.loads((tmp_path / ".devorg" / "report.json").read_text())
    assert sorted(report["criteria"]) == ["1", "2", "3"]  # proven, not a draft


class _EarlyStopClient:
    """A session that tries to end at once and only proves its criteria when sent on."""

    workspace: ClassVar[str] = ""
    stops: ClassVar[list[dict[str, object]]] = []

    def __init__(self, options: object) -> None:
        self.options = options

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def query(self, prompt: str) -> None:
        del prompt

    async def receive_response(self) -> AsyncIterator[object]:
        hooks = cast("Any", self.options).hooks
        stop = hooks["Stop"][0].hooks[0]
        while True:
            output = dict(await stop({"hook_event_name": "Stop"}, None, {"signal": None}))
            self.stops.append(output)
            if output.get("decision") != "block":
                break
            _report(pathlib.Path(self.workspace), PROOF)
        nothing: list[object] = []
        for message in nothing:
            yield message


def test_an_early_stop_in_a_real_delivery_continues_instead_of_ending_as_a_draft(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    _EarlyStopClient.workspace = str(tmp_path)
    _EarlyStopClient.stops.clear()
    adapter = ClaudeCodeAdapter(client_factory=_EarlyStopClient)
    task = Task(
        id="t-GH-1", organization_id="o", project_id="p", external_id="GH-1", title="T", priority="P2"
    )
    adapter.deliver_issue(task, Attempt(id="a-1", task_id="t-GH-1"), MANDATE, "1320s", str(tmp_path))
    assert [stop.get("decision") for stop in _EarlyStopClient.stops] == ["block", None]
    report = json.loads((tmp_path / ".devorg" / "report.json").read_text())
    assert sorted(report["criteria"]) == ["1", "2", "3"]  # every criterion proven, not a draft


def _init_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(path),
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


REBASE_MANDATE = "A rebase of this branch onto origin/main stopped on conflicts. Resolve them."


def test_an_early_stop_in_a_turn_with_no_criteria_is_sent_on_once(tmp_path: Path) -> None:
    heads = _Heads()
    guard = StopGuard(
        workspace=str(tmp_path), criteria=[], deadline=time.monotonic() + 1200, head=heads, budget_s=1320
    )
    first = _stop(guard)
    assert first["decision"] == "block"
    assert "no new commit" in str(first["reason"])
    assert _stop(guard) == {}  # told once already: a second stop may end


def test_a_late_stop_in_a_turn_with_no_criteria_is_allowed(tmp_path: Path) -> None:
    guard = StopGuard(
        workspace=str(tmp_path), criteria=[], deadline=time.monotonic() + 400, head=_Heads(), budget_s=1320
    )
    assert _stop(guard) == {}


class _StopsAtOnceClient:
    """A session that tries to end at once, and finishes its work only when sent on."""

    workspace: ClassVar[str] = ""
    stops: ClassVar[list[dict[str, object]]] = []

    def __init__(self, options: object) -> None:
        self.options = options

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def query(self, prompt: str) -> None:
        del prompt

    async def receive_response(self) -> AsyncIterator[object]:
        stop = cast("Any", self.options).hooks["Stop"][0].hooks[0]
        while True:
            output = dict(await stop({"hook_event_name": "Stop"}, None, {"signal": None}))
            self.stops.append(output)
            if output.get("decision") != "block":
                break
            (pathlib.Path(self.workspace) / "resolved.txt").write_text("done\n")
        nothing: list[object] = []
        for message in nothing:
            yield message


def test_an_early_stop_in_a_rebase_turn_continues_instead_of_ending_as_a_draft(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    _StopsAtOnceClient.workspace = str(tmp_path)
    _StopsAtOnceClient.stops.clear()
    adapter = ClaudeCodeAdapter(client_factory=_StopsAtOnceClient)
    task = Task(
        id="t-GH-1", organization_id="o", project_id="p", external_id="GH-1", title="T", priority="P2"
    )
    adapter.deliver_issue(task, Attempt(id="a-1", task_id="t-GH-1"), REBASE_MANDATE, "1320s", str(tmp_path))
    assert [stop.get("decision") for stop in _StopsAtOnceClient.stops][:2] == ["block", None]
    assert (tmp_path / "resolved.txt").exists()  # the work was done after the early stop, not left


def test_a_report_naming_tests_that_are_not_there_does_not_end_the_attempt(tmp_path: Path) -> None:
    heads = _Heads()
    guard = _guard(tmp_path, heads, left=18 * 60)
    _claim(tmp_path, PROOF)  # the report is written, but no test file backs it
    heads.commit()
    output = _stop(guard)
    assert output["decision"] == "block"
    assert "criteria 1, 2, 3" in str(output["reason"])
    assert "present in the workspace" in str(output["reason"])


def test_evidence_counts_only_for_a_test_its_file_defines(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("def test_one() -> None:\n    pass\n")
    assert proven(str(tmp_path), "tests/test_x.py::test_one")
    assert proven(str(tmp_path), "tests/test_x.py::test_one[case]")
    assert not proven(str(tmp_path), "tests/test_x.py::test_two")
    assert not proven(str(tmp_path), "tests/test_y.py::test_one")
    assert not proven(str(tmp_path), "  ")


class _ClaimsAtOnceClient:
    """A session that writes its report at once and ends, like the 280-second attempt."""

    workspace: ClassVar[str] = ""
    stops: ClassVar[list[dict[str, object]]] = []

    def __init__(self, options: object) -> None:
        self.options = options

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def query(self, prompt: str) -> None:
        del prompt

    async def receive_response(self) -> AsyncIterator[object]:
        stop = cast("Any", self.options).hooks["Stop"][0].hooks[0]
        _claim(pathlib.Path(self.workspace), PROOF)
        while True:
            output = dict(await stop({"hook_event_name": "Stop"}, None, {"signal": None}))
            self.stops.append(output)
            if output.get("decision") != "block":
                break
            _report(pathlib.Path(self.workspace), PROOF)  # sent on, it writes the tests
        nothing: list[object] = []
        for message in nothing:
            yield message


def test_an_early_stop_with_an_unbacked_report_continues_instead_of_ending_as_a_draft(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    _ClaimsAtOnceClient.workspace = str(tmp_path)
    _ClaimsAtOnceClient.stops.clear()
    adapter = ClaudeCodeAdapter(client_factory=_ClaimsAtOnceClient)
    task = Task(
        id="t-GH-1", organization_id="o", project_id="p", external_id="GH-1", title="T", priority="P2"
    )
    adapter.deliver_issue(task, Attempt(id="a-1", task_id="t-GH-1"), MANDATE, "1320s", str(tmp_path))
    assert [stop.get("decision") for stop in _ClaimsAtOnceClient.stops] == ["block", None]
    assert proven(str(tmp_path), PROOF["3"])  # the tests now exist: proven, not a draft
