"""The stop hook keeps a delivery going until its criteria are proven (issue #1145)."""

from __future__ import annotations

import ast
import asyncio
import json
import pathlib
import subprocess
import time
from typing import TYPE_CHECKING, Any, ClassVar, Self, cast

from dev_org.adapters.agents.brief import SESSION_GOAL_RULE
from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.adapters.agents.stop_guard import StopGuard, budget_seconds, criteria_numbers
from dev_org.foundation.state.models import Attempt, Task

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


def _prove(workspace: Path) -> None:
    """Write the three tests and a report that names them, as a finished engine does."""
    (workspace / "proof.py").write_text("def test_a(): ...\ndef test_b(): ...\ndef test_c(): ...\n")
    _report(workspace, {"1": "proof.py::test_a", "2": "proof.py::test_b", "3": "proof.py::test_c"})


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
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_one(): ...\n")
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
    (tmp_path / "t.py").write_text("def a(): ...\ndef b(): ...\ndef c(): ...\n")
    _report(tmp_path, {"1": "t.py::a", "2": "t.py::b", "3": "t.py::c"})
    heads.commit()
    assert _stop(guard) == {}


def test_an_early_stop_on_a_report_naming_unwritten_tests_is_sent_on(tmp_path: Path) -> None:
    """The issue #2082 attempt: a full report, tests never written, stopped at 280 of 1320 s."""
    heads = _Heads()
    guard = StopGuard(
        workspace=str(tmp_path),
        criteria=criteria_numbers(MANDATE),
        deadline=time.monotonic() + 1320 - 280,
        head=heads,
        budget_s=1320,
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("def test_one(): ...\n")
    _report(
        tmp_path,
        {
            "1": "tests/test_x.py::test_one",
            "2": "tests/test_x.py::test_two",
            "3": "tests/test_y.py::test_three",
        },
    )
    heads.commit()
    output = _stop(guard)
    assert output["decision"] == "block"
    assert "criteria 2, 3" in str(output["reason"])
    assert "`path::test` that exists" in str(output["reason"])
    (tmp_path / "tests" / "test_x.py").write_text("def test_one(): ...\ndef test_two(): ...\n")
    (tmp_path / "tests" / "test_y.py").write_text("class TestY:\n    def test_three(self): ...\n")
    _report(
        tmp_path,
        {
            "1": "tests/test_x.py::test_one",
            "2": "tests/test_x.py::test_two[a]",
            "3": "tests/test_y.py::TestY::test_three",
        },
    )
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
                _prove(pathlib.Path(self.workspace))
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
            _prove(pathlib.Path(self.workspace))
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


class _UnwrittenTestsClient(_EarlyStopClient):
    """A session that reports tests it never wrote, then writes them when sent on (issue #2082)."""

    stops: ClassVar[list[dict[str, object]]] = []

    async def receive_response(self) -> AsyncIterator[object]:
        stop = cast("Any", self.options).hooks["Stop"][0].hooks[0]
        workspace = pathlib.Path(self.workspace)
        _report(workspace, {"1": "proof.py::test_a", "2": "proof.py::test_b", "3": "proof.py::test_c"})
        while True:
            output = dict(await stop({"hook_event_name": "Stop"}, None, {"signal": None}))
            self.stops.append(output)
            if output.get("decision") != "block":
                break
            _prove(workspace)
        nothing: list[object] = []
        for message in nothing:
            yield message


def test_an_early_stop_on_a_report_of_unwritten_tests_continues_in_a_real_delivery(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    _UnwrittenTestsClient.workspace = str(tmp_path)
    _UnwrittenTestsClient.stops.clear()
    adapter = ClaudeCodeAdapter(client_factory=_UnwrittenTestsClient)
    task = Task(
        id="t-GH-1", organization_id="o", project_id="p", external_id="GH-1", title="T", priority="P2"
    )
    adapter.deliver_issue(task, Attempt(id="a-1", task_id="t-GH-1"), MANDATE, "1320s", str(tmp_path))
    assert [stop.get("decision") for stop in _UnwrittenTestsClient.stops] == ["block", None]
    assert (tmp_path / "proof.py").exists()  # the tests were written before it ended, not a draft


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


#: The last words of the issue #2020 attempts that ended as drafts (issue #2203).
UNPROVEN = (
    "The quality code now sits in its own folder. This session added no commits, but I re-ran "
    "the checks. I have not proven that `dev-org quality --json` prints the same document."
)


def _stop_saying(guard: StopGuard, words: str) -> dict[str, object]:
    hook_input = {"hook_event_name": "Stop", "last_assistant_message": words}
    return dict(asyncio.run(guard.on_stop(cast("Any", hook_input), None, {"signal": None})))


def _proven_guard(tmp_path: Path, heads: _Heads, *, used: float) -> StopGuard:
    _prove(tmp_path)
    return StopGuard(
        workspace=str(tmp_path),
        criteria=criteria_numbers(MANDATE),
        deadline=time.monotonic() + 1320 - used,
        head=heads,
        budget_s=1320,
    )


def test_an_early_stop_whose_last_words_admit_unproven_work_is_sent_on(tmp_path: Path) -> None:
    """The issue #2020 attempt: a proven report, "I have not proven ...", stopped at 178 of 1320 s."""
    heads = _Heads()
    guard = _proven_guard(tmp_path, heads, used=178)
    output = _stop_saying(guard, UNPROVEN)
    assert output["decision"] == "block"
    assert '"have not proven"' in str(output["reason"])
    assert _stop_saying(guard, "The JSON output is now proven the same by a test.") == {}


def test_an_admitted_gap_is_sent_on_a_bounded_number_of_times(tmp_path: Path) -> None:
    heads = _Heads()
    guard = _proven_guard(tmp_path, heads, used=245)
    decisions = [_stop_saying(guard, UNPROVEN).get("decision") for _ in range(5)]
    assert decisions == ["block", "block", "block", "block", None]  # never held in a loop


def test_an_admitted_gap_past_half_the_time_may_end(tmp_path: Path) -> None:
    heads = _Heads()
    guard = _proven_guard(tmp_path, heads, used=800)
    assert _stop_saying(guard, UNPROVEN) == {}


def test_last_words_without_an_admission_let_a_proven_stop_end(tmp_path: Path) -> None:
    heads = _Heads()
    guard = _proven_guard(tmp_path, heads, used=178)
    heads.commit()
    assert _stop_saying(guard, "Every criterion is proven by a test and the tree is clean.") == {}


#: The opening of the issue #3424 attempts' last words: the report, and no commit (issue #3442).
REPORT_ONLY = '{"intent": ["The status, health and show commands should each depend only on ..."]}'


def test_an_early_proven_stop_with_no_commit_is_told_to_continue_once(tmp_path: Path) -> None:
    """The issue #3424 attempts: proven by tests already there, no commit, stopped at 179 of 1320 s."""
    heads = _Heads()
    guard = _proven_guard(tmp_path, heads, used=179)
    output = _stop_saying(guard, REPORT_ONLY)
    assert output["decision"] == "block"
    assert "no commit" in str(output["reason"])
    heads.commit()
    assert _stop_saying(guard, "A test commit now pins the change.") == {}


#: The opening of the issue #3536 attempts' last words, at their second stop (issue #3546).
ALREADY_THERE = "I checked again and nothing for issue #3536 is missing from the branch, so I'm stopping."


def test_an_early_stop_with_no_commit_is_told_to_continue_again_not_once(tmp_path: Path) -> None:
    """The issue #3536 attempts: sent on once, they stopped again with no commit at 121 to 164 s."""
    heads = _Heads()
    guard = _proven_guard(tmp_path, heads, used=121)
    decisions = [_stop_saying(guard, ALREADY_THERE) for _ in range(5)]
    assert [d.get("decision") for d in decisions] == ["block", "block", "block", "block", None]
    assert "pins each criterion" in str(decisions[1]["reason"])


def test_a_proven_stop_with_no_commit_past_half_the_time_may_end(tmp_path: Path) -> None:
    heads = _Heads()
    guard = _proven_guard(tmp_path, heads, used=800)
    assert _stop_saying(guard, REPORT_ONLY) == {}


class _ProvenWithoutCommitClient(_StopsAtOnceClient):
    """A session whose report is proven at once, that stops with no commit, then commits when sent on."""

    stops: ClassVar[list[dict[str, object]]] = []

    async def receive_response(self) -> AsyncIterator[object]:
        stop = cast("Any", self.options).hooks["Stop"][0].hooks[0]
        workspace = pathlib.Path(self.workspace)
        _prove(workspace)
        while True:
            hook_input = {"hook_event_name": "Stop", "last_assistant_message": REPORT_ONLY}
            output = dict(await stop(hook_input, None, {"signal": None}))
            self.stops.append(output)
            if output.get("decision") != "block":
                break
            (workspace / "narrowed.py").write_text("NARROWED = True\n")
            _commit_all(workspace, "refactor: Narrow the commands")
        nothing: list[object] = []
        for message in nothing:
            yield message


def _commit_all(workspace: Path, message: str) -> None:
    subprocess.run(["git", "add", "narrowed.py"], cwd=workspace, check=True)
    identity = ["-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(["git", *identity, "commit", "-qm", message], cwd=workspace, check=True)


def test_an_early_proven_stop_with_no_commit_continues_instead_of_ending_as_a_draft(
    tmp_path: Path,
) -> None:
    _init_repo(tmp_path)
    _ProvenWithoutCommitClient.workspace = str(tmp_path)
    _ProvenWithoutCommitClient.stops.clear()
    adapter = ClaudeCodeAdapter(client_factory=_ProvenWithoutCommitClient)
    task = Task(
        id="t-GH-1", organization_id="o", project_id="p", external_id="GH-1", title="T", priority="P2"
    )
    adapter.deliver_issue(task, Attempt(id="a-1", task_id="t-GH-1"), MANDATE, "1320s", str(tmp_path))
    assert [stop.get("decision") for stop in _ProvenWithoutCommitClient.stops] == ["block", None]
    log = subprocess.run(
        ["git", "log", "--format=%s"], cwd=tmp_path, capture_output=True, text=True, check=True
    )
    assert "refactor: Narrow the commands" in log.stdout  # the work was committed, not left a draft


class _AdmitsUnprovenClient(_StopsAtOnceClient):
    """A session with a proven report that says it has not proven one point, then proves it."""

    stops: ClassVar[list[dict[str, object]]] = []

    async def receive_response(self) -> AsyncIterator[object]:
        stop = cast("Any", self.options).hooks["Stop"][0].hooks[0]
        workspace = pathlib.Path(self.workspace)
        _prove(workspace)
        words = UNPROVEN
        while True:
            hook_input = {"hook_event_name": "Stop", "last_assistant_message": words}
            output = dict(await stop(hook_input, None, {"signal": None}))
            self.stops.append(output)
            if output.get("decision") != "block":
                break
            (workspace / "test_json_same.py").write_text("def test_json_output_is_the_same(): ...\n")
            words = "A test now proves the JSON output is the same."
        nothing: list[object] = []
        for message in nothing:
            yield message


def test_an_early_stop_admitting_unproven_work_continues_instead_of_ending_as_a_draft(
    tmp_path: Path,
) -> None:
    _init_repo(tmp_path)
    _AdmitsUnprovenClient.workspace = str(tmp_path)
    _AdmitsUnprovenClient.stops.clear()
    adapter = ClaudeCodeAdapter(client_factory=_AdmitsUnprovenClient)
    task = Task(
        id="t-GH-1", organization_id="o", project_id="p", external_id="GH-1", title="T", priority="P2"
    )
    adapter.deliver_issue(task, Attempt(id="a-1", task_id="t-GH-1"), MANDATE, "1320s", str(tmp_path))
    assert [stop.get("decision") for stop in _AdmitsUnprovenClient.stops] == ["block", None]
    assert (tmp_path / "test_json_same.py").exists()  # the gap was proven before it ended


class _AlreadyThereClient(_StopsAtOnceClient):
    """A session that says the branch already holds the change twice, then commits a pinning test."""

    stops: ClassVar[list[dict[str, object]]] = []

    async def receive_response(self) -> AsyncIterator[object]:
        stop = cast("Any", self.options).hooks["Stop"][0].hooks[0]
        workspace = pathlib.Path(self.workspace)
        _prove(workspace)
        while True:
            hook_input = {"hook_event_name": "Stop", "last_assistant_message": ALREADY_THERE}
            output = dict(await stop(hook_input, None, {"signal": None}))
            self.stops.append(output)
            if output.get("decision") != "block":
                break
            if len(self.stops) == 2:  # the second sending-on is the one that is heeded
                (workspace / "narrowed.py").write_text("PINNED = True\n")
                _commit_all(workspace, "test: Pin the narrowed contracts")
        nothing: list[object] = []
        for message in nothing:
            yield message


def test_a_second_early_stop_saying_the_branch_holds_it_ends_with_a_commit_not_a_draft(
    tmp_path: Path,
) -> None:
    _init_repo(tmp_path)
    _AlreadyThereClient.workspace = str(tmp_path)
    _AlreadyThereClient.stops.clear()
    adapter = ClaudeCodeAdapter(client_factory=_AlreadyThereClient)
    task = Task(
        id="t-GH-1", organization_id="o", project_id="p", external_id="GH-1", title="T", priority="P2"
    )
    adapter.deliver_issue(task, Attempt(id="a-1", task_id="t-GH-1"), MANDATE, "1320s", str(tmp_path))
    assert [stop.get("decision") for stop in _AlreadyThereClient.stops] == ["block", "block", None]
    log = subprocess.run(
        ["git", "log", "--format=%s"], cwd=tmp_path, capture_output=True, text=True, check=True
    )
    assert "test: Pin the narrowed contracts" in log.stdout  # a commit to deliver, not a draft


#: The engine guards and helpers that read the engine contract from the core (issue #3492).
ENGINE_GUARDS = (
    "credential_guard.py",
    "stop_guard.py",
    "sandbox/engine.py",
    "sandbox_quarantine.py",
    "scripted_engine.py",
    "report_place.py",
)


def _import_sources(path: pathlib.Path) -> set[str]:
    """The modules ``path`` names in its ``from ... import`` lines."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}


def test_the_engine_guards_read_the_engine_contract_from_the_core() -> None:
    agents = pathlib.Path(__file__).resolve().parents[5] / "src" / "dev_org" / "adapters" / "agents"
    sources = {name: _import_sources(agents / name) for name in ENGINE_GUARDS}
    assert not [name for name, found in sources.items() if "dev_org.adapters.agents.protocol" in found]
    assert all("dev_org.model.contracts.adapter_contracts.engine" in found for found in sources.values())


def _git_head(workspace: str) -> str:
    done = subprocess.run(
        ["git", "-C", workspace, "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _commit_everything(path: Path, message: str) -> None:
    subprocess.run(["git", "-C", str(path), "add", "-A"], check=True)
    identity = ["-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(["git", "-C", str(path), *identity, "commit", "-qm", message], check=True)


def test_an_early_proven_stop_with_uncommitted_changes_is_told_to_continue(tmp_path: Path) -> None:
    """Issue #4066: a proven report and a commit, but loose work left at 477 of 1320 seconds."""
    _init_repo(tmp_path)
    (tmp_path / "core.py").write_text("x = 1\n")
    _commit_everything(tmp_path, "start")
    guard = StopGuard.for_delivery(mandate=MANDATE, budget="1320s", workspace=str(tmp_path), head=_git_head)
    _prove(tmp_path)
    _commit_everything(tmp_path, "the proven change")
    (tmp_path / "core.py").write_text("x = 2\n")  # the last step, never committed
    blocked = _stop(guard)
    assert blocked["decision"] == "block"
    assert "core.py" in str(blocked["reason"])
    assert "not committed" in str(blocked["reason"])


def test_an_early_stop_no_longer_ends_as_a_draft_once_its_loose_work_is_committed(tmp_path: Path) -> None:
    """Issue #4066: sent on, the engine commits its loose change, and only then may it end."""
    _init_repo(tmp_path)
    (tmp_path / "core.py").write_text("x = 1\n")
    _commit_everything(tmp_path, "start")
    guard = StopGuard.for_delivery(mandate=MANDATE, budget="1320s", workspace=str(tmp_path), head=_git_head)
    _prove(tmp_path)
    _commit_everything(tmp_path, "the proven change")
    (tmp_path / "core.py").write_text("x = 2\n")
    assert _stop(guard)["decision"] == "block"
    _commit_everything(tmp_path, "the last step")
    assert _stop(guard) == {}
    status = subprocess.run(
        ["git", "-C", str(tmp_path), "status", "--porcelain", "--untracked-files=no"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert status.stdout == ""  # the work is on the branch, not lost in a draft


def test_a_late_stop_with_uncommitted_changes_may_still_end(tmp_path: Path) -> None:
    heads = _Heads()
    guard = StopGuard(
        workspace=str(tmp_path),
        criteria=criteria_numbers(MANDATE),
        deadline=time.monotonic() + 400,
        head=heads,
        budget_s=1320,
    )
    guard.loose = lambda _workspace: ["core.py"]
    _prove(tmp_path)
    heads.commit()
    assert _stop(guard) == {}
