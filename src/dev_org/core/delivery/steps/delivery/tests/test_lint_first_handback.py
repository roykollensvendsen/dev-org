"""A lint error goes back to the engine before the full local checks (issue #6329).

On 31.12 PR #6326 left a PLC0207 finding in ``trial.py`` while its 299 tests
passed. The full checks took 414 s to name it, no time was left for a turn,
and the draft was pushed red. These tests replay it: the changed files are
linted first, the engine gets the finding, and the full check runs once.
"""

from __future__ import annotations

import argparse
import operator
import pathlib
import subprocess
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

from dev_org.core.delivery.checks.checks_handback import Room
from dev_org.core.delivery.checks.lint_first import LINT_FIRST_EVENT, lint_first, lint_mandate
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery import attempt as attempt_module
from dev_org.core.delivery.steps.delivery.tests.test_delivery import FakeBoard, FakeGateway, FakeGit
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run as attempt_run

if TYPE_CHECKING:
    from collections.abc import Mapping

    import pytest

BRANCH = "devorg/6315-trial"
FULL_CHECK = "uv run --all-extras dev-org check"
TRIAL = "src/trial.py"
BAD = "parts = name.split('.')[0]\n"
FIXED = "parts = name.split('.', 1)[0]\n"
FINDING = f"{TRIAL}:117:5: PLC0207 Accessing only the first element of `str.split()` [*]"
_DELIVERY_S = 30 * 60


def _git(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _branch_with_a_finding(tmp_path: pathlib.Path) -> pathlib.Path:
    """A workspace whose branch adds ``trial.py`` holding the finding; main has no remote."""
    work = tmp_path / "work"
    (work / "src").mkdir(parents=True)
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "test@dev-org.local")
    _git(work, "config", "user.name", "dev-org test")
    (work / "README.md").write_text("x\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "init")
    _git(work, "checkout", "-b", BRANCH)
    (work / TRIAL).write_text(BAD)
    _git(work, "add", ".")
    _git(work, "commit", "-m", "feat: add the trial")
    return work


class Machine:
    """The checks' runner and the engine as one double, writing one log of what ran in order."""

    def __init__(self, work: pathlib.Path) -> None:
        self.work = work
        self.log: list[str] = []
        self.mandates: list[str] = []

    def __call__(
        self, command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        del cwd, env, timeout
        self.log.append(command)
        if "ruff check" in command and BAD in (self.work / TRIAL).read_text():
            return subprocess.CompletedProcess(command, 1, f"{FINDING}\nFound 1 error.\n", "")
        return subprocess.CompletedProcess(command, 0, "All checks passed!\n", "")

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        del task, attempt, budget
        self.log.append("engine turn")
        self.mandates.append(mandate)
        (pathlib.Path(workspace) / TRIAL).write_text(FIXED)
        _git(pathlib.Path(workspace), "commit", "-am", "fix: keep one split")
        return ""


def _runner(work: pathlib.Path, machine: Machine, monkeypatch: pytest.MonkeyPatch) -> DeliveryRunner:
    runner = DeliveryRunner(
        workspace=work,
        gateway=FakeGateway(board=FakeBoard(title="Trial"), git=FakeGit()),
        engine=cast("Any", machine),
        engine_budget_s=_DELIVERY_S,
        verify_commands=(FULL_CHECK,),
        last_check_time_s=414,
    )
    runner.check_runner = machine
    runner.lint_for = delivery_wiring.changed_lint_commands
    delivery = "dev_org.core.delivery.steps.delivery.attempt"
    monkeypatch.setattr(f"{delivery}.refuse_strays", lambda *_a, **_k: None)
    monkeypatch.setattr(f"{delivery}.rewrite_generated", lambda *_a, **_k: [])
    monkeypatch.setattr(f"{delivery}.history_rewrite.mend_delivery_messages", lambda *_a, **_k: None)
    for name in ("_push", "_retrail", "_mending", "_record_checks_measured"):
        monkeypatch.setattr(runner, name, lambda *_a, **_k: None)
    return runner


def _publish(runner: DeliveryRunner, *, elapsed_s: float) -> dict[str, object]:
    """Run the attempt's publish-and-verify step with the engine stopped ``elapsed_s`` in."""
    run = operator.attrgetter("_Run")(attempt_module)(
        external_id="GH-6315",
        title="Trial",
        issue={"body": ""},
        task=SimpleNamespace(id="t-GH-6315", external_id="GH-6315"),
        attempt=SimpleNamespace(id="a-1"),
        branch=BRANCH,
        budget=_DELIVERY_S,
        started=time.monotonic() - elapsed_s,
    )
    verified = operator.methodcaller("_publish_and_verify", run, lambda: None)(runner)
    found: dict[str, object] = verified.verification
    return found


def test_a_replay_of_pr_6326_hands_the_lint_finding_back_before_the_full_check(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1, AC2: the PLC0207 output reaches the engine first; the full check runs once, after the fix."""
    work = _branch_with_a_finding(tmp_path)
    machine = Machine(work)
    runner = _runner(work, machine, monkeypatch)
    events: list[dict[str, object]] = []
    monkeypatch.setattr(runner, "_emit", events.append)

    verification = _publish(runner, elapsed_s=18 * 60)

    assert len(machine.mandates) == 1
    assert FINDING in machine.mandates[0]
    assert machine.log.count(FULL_CHECK) == 1
    turn = machine.log.index("engine turn")
    assert machine.log.index(FULL_CHECK) > turn
    linted_again = [command for command in machine.log[turn:] if "ruff" in command]
    assert len(linted_again) == 2  # check and format, before the full check
    assert all(machine.log.index(command, turn) < machine.log.index(FULL_CHECK) for command in linted_again)
    assert all(TRIAL in command for command in machine.log if "ruff" in command)
    (lint_event,) = [event for event in events if event["event_type"] == LINT_FIRST_EVENT]
    payload: Any = lint_event["payload"]
    assert payload["given"] is True
    assert payload["after_turn"] == []
    results: Any = verification["results"]
    assert [item["passed"] for item in results] == [True]


def test_clean_lint_gives_no_turn_and_the_full_check_runs_once(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = _branch_with_a_finding(tmp_path)
    (work / TRIAL).write_text(FIXED)
    _git(work, "commit", "-am", "fix: keep one split")
    machine = Machine(work)
    runner = _runner(work, machine, monkeypatch)
    monkeypatch.setattr(runner, "_emit", lambda _record: None)

    _publish(runner, elapsed_s=18 * 60)

    assert machine.mandates == []
    assert machine.log.count(FULL_CHECK) == 1
    assert machine.log.index(FULL_CHECK) > max(
        i for i, command in enumerate(machine.log) if "ruff" in command
    )


def _lint_run(room: Room) -> tuple[dict[str, object] | None, list[int]]:
    turns: list[int] = []
    decided = lint_first(
        ("uv run ruff check src/trial.py",),
        run=lambda _gate: (1, FINDING),
        room=lambda lint_s: room._replace(rerun_s=room.rerun_s + lint_s),
        engine_turn=lambda _prompt, left: turns.append(left),
    )
    return decided, turns


def test_a_lint_failure_with_no_room_left_gives_no_turn() -> None:
    """A turn that would push the full checks past the budget is not given; the trace says why."""
    decided, turns = _lint_run(Room(_DELIVERY_S, 1500.0, 414.0))
    assert turns == []
    assert decided is not None
    assert decided["given"] is False
    assert decided["failed_gates"] == ["uv run ruff check src/trial.py"]


def test_the_turn_leaves_the_full_checks_their_time() -> None:
    """Engine done at 18 minutes, 414 s of full checks: the turn ends in time for them."""
    decided, turns = _lint_run(Room(_DELIVERY_S, 18 * 60.0, 414.0))
    assert decided is not None
    assert decided["given"] is True
    (turn,) = turns
    assert 18 * 60 + turn + 414 <= _DELIVERY_S


def test_the_prompt_holds_each_gates_whole_output() -> None:
    output = "\n".join(f"{TRIAL}:{n}:1: E501 Line too long" for n in range(40))
    prompt = lint_mandate([{"command": "uv run ruff check src/trial.py", "output": output}])
    assert output in prompt
    assert "uv run ruff check src/trial.py" in prompt


def test_only_changed_python_files_are_linted() -> None:
    assert delivery_wiring.changed_lint_commands(["README.md"]) == ()
    check, fmt = delivery_wiring.changed_lint_commands(["src/a b.py", "docs/x.md"])
    assert check.startswith("uv run ruff check")
    assert "'src/a b.py'" in check
    assert fmt.startswith("uv run ruff format --check")
    assert "docs/x.md" not in fmt


def test_the_delivery_runner_dev_org_builds_lints_its_changed_files_first(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real flow: ``dev-org deliver``'s runner gets the lint gates over the changed files."""
    settings = tmp_path / "settings"
    settings.mkdir()
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(settings))
    monkeypatch.setattr(delivery_wiring, "CONFIG_DIR", settings)
    run = operator.attrgetter("_Run")(attempt_run)(
        seams=delivery_wiring,
        args=argparse.Namespace(repo="owner/repo"),
        external_id="GH-6329",
        delivered=None,
        workspace=tmp_path / "checkout",
    )
    runner = operator.attrgetter("_runner")(attempt_run)(run, None, None, None)
    assert runner.lint_for is delivery_wiring.changed_lint_commands
