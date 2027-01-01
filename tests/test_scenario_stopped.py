"""A scenario run tells an issue dev-org gave up on from one that ran out of time (issue #2749).

The real command runs with the real ``gh`` watch. Only the ``gh`` answers,
the board that files the issue and the loop are stand-ins. One test runs the
attempts themselves through the real delivery, on a stand-in board (issue #2838).
"""

from __future__ import annotations

import json
import pathlib
import subprocess
from typing import TYPE_CHECKING, Any

import pytest
from tests.test_stopped_note_posted import _Board, _Rig

from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.adapters.gateway.scenario.watch import GhCaseWatch
from dev_org.cli import build_parser
from dev_org.core.delivery.steps.delivery import DeliveryError
from dev_org.core.merge.gate.comments import AttemptsFailedFacts, render_attempts_failed_comment
from dev_org.entries.commands import scenario as scenario_cmd
from dev_org.entries.commands.scenario import scenario_run as run_cmd

if TYPE_CHECKING:
    from collections.abc import Callable

GUIDE = pathlib.Path(__file__).parent.parent / "docs" / "development" / "synthetic-scenario.md"

SCENARIO = """
[[case]]
key = "hopeless"
title = "A case"
body = "Scripted: never"
outcome = "stopped"
"""

STOPPED_NOTE = render_attempts_failed_comment(
    1,
    AttemptsFailedFacts(attempts_failed=3, attempts_max=3, last_failure="The last one changed nothing."),
)


class EmptyBoard:
    """A test project with nothing open and no prepared change; it files its one issue as number 1."""

    def open_pull_requests(self) -> list[str]:
        return []

    def open_issues(self) -> list[str]:
        return []

    def branches(self) -> list[str]:
        return ["main"]

    def file_issue(self, **_: object) -> str:
        return "1"


class HopelessBoard(_Board):
    """A board whose one issue asks the scripted engine to fail every attempt."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        return super().read_issue(external_id) | {"body": "Guess the numbers.\n\nScripted: never\n"}

    def update_issue(self, _external_id: str, fields: dict[str, object]) -> None:
        self.state = str(fields["state"])


class IdleLoop:
    """A loop that never changes anything: the recorded answers already hold the end."""

    def look(self) -> None:
        """Nothing to do."""

    def stop(self) -> None:
        """Nothing to stop."""


Run = tuple[int, dict[str, Any]]


@pytest.fixture
def run_with(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> Callable[..., Run]:
    """Run the one-case scenario on an issue with these comments: exit code and JSON row."""
    file = tmp_path / "scenario.toml"
    file.write_text(SCENARIO, encoding="utf-8")
    ticks = iter(range(100))
    monkeypatch.setenv("DEVORG_ENGINE_SCRIPT", "script.toml")
    monkeypatch.setattr(scenario_cmd, "BOARD_FACTORY", lambda _repo: EmptyBoard())
    monkeypatch.setattr(run_cmd, "LOOP_FACTORY", IdleLoop)
    monkeypatch.setattr(run_cmd, "CLOCK", lambda: next(ticks))

    def _run(*comments: str, state: str = "OPEN") -> Run:
        issue = {
            "state": state,
            "stateReason": "COMPLETED" if state == "CLOSED" else None,
            "comments": [{"body": body} for body in comments],
        }

        def run_gh(command: list[str], **_: str) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(command, 0, json.dumps(issue), "")

        monkeypatch.setattr(run_cmd, "WATCH_FACTORY", lambda repo: GhCaseWatch(repo, run_gh))
        argv = ["scenario", "run", "--repo", "me/test", "--file", str(file), "--limit", "3", "--json"]
        code = scenario_cmd.scenario(build_parser().parse_args(argv))
        return code, json.loads(capsys.readouterr().out)["cases"][0]

    return _run


def test_a_stopped_note_ends_the_case_and_without_it_time_runs_out(run_with: Callable[..., Run]) -> None:
    code, row = run_with("I will look at this.", STOPPED_NOTE)
    assert (code, row["actual"], row["passed"]) == (0, "stopped", True)

    code, row = run_with("I think dev-org stopped here.")
    assert (code, row["actual"], row["passed"]) == (1, "timed-out", False)


def test_an_issue_that_merged_after_a_stop_is_not_stopped(run_with: Callable[..., Run]) -> None:
    code, row = run_with(STOPPED_NOTE, state="CLOSED")
    assert (code, row["actual"], row["passed"]) == (1, "merged", False)


def test_three_attempts_that_can_never_succeed_leave_the_issue_open_with_one_note(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _Rig(tmp_path, monkeypatch)
    rig.board = HopelessBoard()
    rig.gateway = rig.board
    for _ in range(3):
        assert rig.board.comments == []
        with pytest.raises(DeliveryError, match="the engine could not deliver: Scripted: never"):
            rig.deliver(ScriptedEngine())

    assert rig.board.state == "open"
    assert len(rig.board.notes()) == 1
    assert rig.board.comments == rig.board.notes()
    assert rig.board.prs == {}


def test_the_guide_says_the_hopeless_case_fails_each_attempt_with_an_error() -> None:
    guide = " ".join(GUIDE.read_text(encoding="utf-8").split())
    assert "`Scripted: never` makes every attempt fail with an engine error" in guide
    assert "`Scripted: never` ends without an error" not in guide
    assert "reports the case as `merged`" not in guide


def test_the_guide_lists_the_outcome_the_case_and_how_a_run_knows() -> None:
    guide = " ".join(GUIDE.read_text(encoding="utf-8").split())
    assert "`merged-after-retry` or `stopped`;" in guide
    assert "| `never-succeeds` | an issue that can never be delivered | stopped |" in guide
    assert "- `stopped`: the issue is open and carries dev-org's `stopped` note" in guide
    assert STOPPED_NOTE.splitlines()[-1] in guide
