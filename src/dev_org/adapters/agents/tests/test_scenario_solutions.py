"""Reset refuses a test project that lacks a prepared change, before any write (issue #2602)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.scripted_engine import solution_branch
from dev_org.cli import build_parser
from dev_org.core.generation.scenarios.scenario import SOLUTION_PREFIX
from dev_org.entries.commands import scenario as scenario_cmd

if TYPE_CHECKING:
    import pathlib

SCENARIO = """
name = "four"

[[case]]
key = "easy"
title = "An easy fix"
body = "Fix it."
labels = ["ready"]
outcome = "merged"

[[case]]
key = "second-try"
title = "A fix that needs two attempts"
body = "Fix it after {issue:easy}."
outcome = "merged-after-retry"

[[case]]
key = "too-big"
title = "A change too big for one delivery"
body = "Do everything."
outcome = "split"

[[case]]
key = "no-files"
title = "A change that names no files"
body = "Do something."
outcome = "refused"
reason = "no list of files"
"""


class RecordingBoard:
    """A test project with one of everything open, which writes down each change made to it."""

    def __init__(self, solutions: tuple[str, ...]) -> None:
        self.solutions = solutions
        self.writes: list[str] = []
        self._filed = 0

    def open_pull_requests(self) -> list[str]:
        return ["4"]

    def close_pull_request(self, number: str) -> None:
        self.writes.append(f"close pull request {number}")

    def open_issues(self) -> list[str]:
        return ["1"]

    def close_issue(self, number: str) -> None:
        self.writes.append(f"close issue {number}")

    def branches(self) -> list[str]:
        return ["main", "devorg/1-old", *self.solutions]

    def delete_branch(self, name: str) -> None:
        self.writes.append(f"delete {name}")

    def ensure_label(self, name: str) -> None:
        self.writes.append(f"label {name}")

    def file_issue(self, *, title: str, body: str, labels: tuple[str, ...]) -> str:
        self._filed += 1
        self.writes.append(f"file {title} | {body} | {','.join(labels)}")
        return str(10 + self._filed)


def _command(
    action: str, board: RecordingBoard, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> int:
    """Run ``dev-org scenario <action>`` against the stand-in board."""
    file = tmp_path / "scenario.toml"
    file.write_text(SCENARIO, encoding="utf-8")
    monkeypatch.setenv("DEVORG_ENGINE_SCRIPT", "script.toml")
    monkeypatch.setattr(scenario_cmd, "BOARD_FACTORY", lambda _repo: board)
    args = build_parser().parse_args(["scenario", action, "--repo", "me/test", "--file", str(file)])
    return scenario_cmd.scenario(args)


@pytest.mark.parametrize(
    ("present", "missing"),
    [
        ((), "solutions/easy, solutions/second-try"),
        (("solutions/easy",), "solutions/second-try"),
        (("solutions/second-try", "solutions/easy-2"), "solutions/easy"),
    ],
)
def test_missing_changes_are_all_named_and_exit_with_one(
    present: tuple[str, ...],
    missing: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    board = RecordingBoard(present)

    assert _command("reset", board, monkeypatch, tmp_path) == 1

    assert capsys.readouterr().out.endswith(f"missing prepared branches: {missing}\n")
    assert board.writes == []


def test_a_scenario_run_stops_at_the_refused_reset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    board = RecordingBoard(())

    assert _command("run", board, monkeypatch, tmp_path) == 1

    assert "solutions/easy, solutions/second-try" in capsys.readouterr().out
    assert board.writes == []


def test_a_refused_reset_writes_nothing_and_a_complete_project_is_reset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    refused = RecordingBoard(("solutions/easy",))
    assert _command("reset", refused, monkeypatch, tmp_path) == 1
    assert refused.writes == []

    complete = RecordingBoard(("solutions/easy", "solutions/second-try"))
    assert _command("reset", complete, monkeypatch, tmp_path) == 0
    assert complete.writes == [
        "close pull request 4",
        "close issue 1",
        "delete devorg/1-old",
        "label ready",
        "file An easy fix | Fix it. | ready",
        "file A fix that needs two attempts | Fix it after #11. | ",
        "file A change too big for one delivery | Do everything. | ",
        "file A change that names no files | Do something. | ",
    ]


def test_reset_looks_for_the_branch_the_scripted_engine_applies() -> None:
    assert solution_branch("Solution: easy\n", "7") == f"{SOLUTION_PREFIX}easy"
