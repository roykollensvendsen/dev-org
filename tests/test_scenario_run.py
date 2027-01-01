"""A scenario run reports expected and actual per case (issue #1348)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from dev_org.cli import build_parser
from dev_org.core.generation.scenarios.scenario_run import CaseObservation
from dev_org.entries.commands import scenario as scenario_cmd
from dev_org.entries.commands.scenario import scenario_run as run_cmd

if TYPE_CHECKING:
    import pathlib

SCENARIO = """
name = "two"

[[case]]
key = "easy"
title = "An easy fix"
body = "Fix it."
outcome = "merged"

[[case]]
key = "too-big"
title = "A change too big for one delivery"
body = "Do everything."
outcome = "split"
"""


class LocalBoard:
    """An in-memory test project that only files issues."""

    def __init__(self) -> None:
        self.filed: list[str] = []

    def open_pull_requests(self) -> list[str]:
        return []

    def close_pull_request(self, number: str) -> None:
        raise AssertionError(number)

    def open_issues(self) -> list[str]:
        return []

    def close_issue(self, number: str) -> None:
        raise AssertionError(number)

    def branches(self) -> list[str]:
        return ["main", "solutions/easy"]

    def delete_branch(self, name: str) -> None:
        raise AssertionError(name)

    def ensure_label(self, name: str) -> None:
        """Labels are not checked here."""

    def file_issue(self, *, title: str, body: str, labels: tuple[str, ...]) -> str:
        self.filed.append(f"{title}: {body} {labels}")
        return str(len(self.filed))


class Clock:
    """A clock that moves only when the scripted loop looks."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class ScriptedRig:
    """The loop and the watch at once: each look plays one scripted step on every issue."""

    def __init__(self, clock: Clock) -> None:
        #: Per issue, the outcome the scripted engine reaches: both merge, so ``too-big`` fails.
        self.script = {"1": "merged", "2": "merged"}
        self.clock = clock
        self.looks = 0
        self.stopped = False

    def look(self) -> None:
        self.looks += 1
        self.clock.now += 10

    def stop(self) -> None:
        self.stopped = True

    def observe(self, number: str) -> CaseObservation:
        if self.looks < 4:
            return CaseObservation()
        # Pick at 0s, PR at 10s, green CI at 30s, merge at 40s.
        return CaseObservation(outcome=self.script[number], picked=0, pr_opened=10, ci_green=30, merged=40)


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> tuple[ScriptedRig, pathlib.Path]:
    clock = Clock()
    stand_in = ScriptedRig(clock)
    monkeypatch.setenv("DEVORG_ENGINE_SCRIPT", str(tmp_path / "script.toml"))
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(run_cmd, "COMMIT", lambda: "abc1234")
    monkeypatch.setattr(scenario_cmd, "BOARD_FACTORY", lambda _repo: LocalBoard())
    monkeypatch.setattr(run_cmd, "LOOP_FACTORY", lambda: stand_in)
    monkeypatch.setattr(run_cmd, "WATCH_FACTORY", lambda _repo: stand_in)
    monkeypatch.setattr(run_cmd, "CLOCK", clock)
    file = tmp_path / "scenario.toml"
    file.write_text(SCENARIO, encoding="utf-8")
    return stand_in, file


def _main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    return scenario_cmd.scenario(args)


def test_run_resets_drives_the_loop_and_stops_it(rig: tuple[ScriptedRig, pathlib.Path]) -> None:
    stand_in, file = rig
    _main(["scenario", "run", "--repo", "me/test", "--file", str(file)])
    assert stand_in.looks == 4
    assert stand_in.stopped


def test_two_case_run_reports_one_pass_and_one_fail(
    rig: tuple[ScriptedRig, pathlib.Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _, file = rig
    code = _main(["scenario", "run", "--repo", "me/test", "--file", str(file)])
    out = capsys.readouterr().out
    assert code == 1
    assert "pass #1 easy: expected merged, actual merged" in out
    assert "FAIL #2 too-big: expected split, actual merged" in out
    assert "pick->PR 10s, PR->green 20s, green->merge 10s" in out
    assert "1 of 2 cases passed" in out


def test_json_report_has_one_row_per_case(
    rig: tuple[ScriptedRig, pathlib.Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _, file = rig
    _main(["scenario", "run", "--repo", "me/test", "--file", str(file), "--json"])
    report = json.loads(capsys.readouterr().out)
    assert [(c["key"], c["passed"]) for c in report["cases"]] == [("easy", True), ("too-big", False)]
    assert report["cases"][0]["pr_to_green"] == 20
    assert report["passed"] == 1


def test_a_case_that_never_ends_times_out(
    rig: tuple[ScriptedRig, pathlib.Path], capsys: pytest.CaptureFixture[str]
) -> None:
    stand_in, file = rig
    _main(["scenario", "run", "--repo", "me/test", "--file", str(file), "--limit", "20"])
    assert "actual timed-out" in capsys.readouterr().out
    assert stand_in.stopped


def test_a_finished_run_is_kept_as_one_history_line(
    rig: tuple[ScriptedRig, pathlib.Path], tmp_path: pathlib.Path
) -> None:
    _, file = rig
    _main(["scenario", "run", "--repo", "me/test", "--file", str(file)])
    lines = (tmp_path / "state" / "scenario-history.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    kept = json.loads(lines[0])
    assert (kept["scenario"], kept["commit"]) == ("two", "abc1234")
    assert kept["started"]
    assert kept["cases"][0] == {
        "key": "easy",
        "outcome": "merged",
        "expected": "merged",
        "pick_to_pr": 10,
        "pr_to_green": 20,
        "green_to_merge": 10,
    }


def test_history_prints_the_kept_runs_oldest_first(
    rig: tuple[ScriptedRig, pathlib.Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _, file = rig
    for _ in range(2):
        _main(["scenario", "run", "--repo", "me/test", "--file", str(file)])
    capsys.readouterr()
    assert _main(["scenario", "run", "--history"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert "two at abc1234: easy merged 10s/20s/10s; too-big merged" in lines[0]
    assert _main(["scenario", "run", "--history", "--json"]) == 0
    runs = json.loads(capsys.readouterr().out)
    assert [run["scenario"] for run in runs] == ["two", "two"]


@pytest.mark.usefixtures("rig")
def test_an_empty_history_says_so_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert _main(["scenario", "run", "--history"]) == 0
    assert "no scenario run has been kept yet" in capsys.readouterr().out
