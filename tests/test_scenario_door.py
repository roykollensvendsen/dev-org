"""The scenario commands reach the core through one door (issue #3595, epic #3322)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from tests import test_architecture as rules
from tests.test_interfaces_import_no_adapter import adapter_imports

from dev_org.cli import build_parser
from dev_org.entries.commands import scenario as scenario_cmd
from dev_org.entries.commands.scenario import scenario_run as run_cmd
from dev_org.model.contracts.adapter_contracts.scenario import CaseObservation

if TYPE_CHECKING:
    import pathlib

    import pytest

SCENARIOS = rules.CORE / "generation" / "scenarios"
DOOR = SCENARIOS / "scenario_door.py"
COMMANDS = ("scenario/__init__.py", "scenario/scenario_run.py")
#: Every scenario module of the core that the door hides, also one added later.
BEHIND_THE_DOOR = tuple(
    f"dev_org.core.generation.scenarios.{path.stem}"
    for path in sorted(SCENARIOS.glob("scenario*"))
    if path != DOOR
)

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


class StandInBoard:
    """An in-memory test project with nothing open, which only files issues."""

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
        self.filed.append(f"{title} {body} {labels}")
        return str(len(self.filed))


class StandInRig:
    """The loop and the watch at once: every issue is merged, its checks green after ``green`` seconds."""

    def __init__(self, green: float) -> None:
        self.green = green

    def look(self) -> None:
        """Nothing to do: every issue has ended already."""

    def stop(self) -> None:
        """Nothing to stop."""

    def observe(self, number: str) -> CaseObservation:
        del number
        return CaseObservation(
            outcome="merged", picked=0, pr_opened=10, ci_green=self.green, merged=self.green + 10
        )


def test_the_scenario_commands_import_only_the_door(tmp_path: pathlib.Path) -> None:
    """AC1: the three commands use the door and name no module behind it, also not for a type."""
    assert "dev_org.core.generation.scenarios.scenario" in BEHIND_THE_DOOR
    commands = rules.SRC / "entries" / "commands"
    assert rules.forbidden_imports(commands, BEHIND_THE_DOOR) == []
    through = rules.forbidden_imports(commands, ("dev_org.core.generation.scenarios.scenario_door",))
    assert {line.split(":")[0] for line in through} == set(COMMANDS)
    late = "if TYPE_CHECKING:\n    from dev_org.core.generation.scenarios.scenario_run import CaseRow\n"
    (tmp_path / "late.py").write_text(late, encoding="utf-8")
    assert rules.forbidden_imports(tmp_path, BEHIND_THE_DOOR) == [
        "late.py: imports dev_org.core.generation.scenarios.scenario_run.CaseRow"
    ]


def test_the_scenario_door_knows_no_adapter() -> None:
    """AC2: the door imports no adapter layer and nothing from the commands."""
    assert adapter_imports(DOOR) == []
    upward = rules.forbidden_imports(rules.CORE, ("dev_org.entries.commands",))
    assert not [line for line in upward if line.startswith(f"{DOOR.relative_to(rules.CORE)}:")]


def _printed(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str]:
    """How ``dev-org scenario run`` with these arguments ends, and what it prints."""
    code = scenario_cmd.scenario(build_parser().parse_args(["scenario", "run", *argv]))
    return code, capsys.readouterr().out


def _case(key: str, expected: str, green: float) -> dict[str, object]:
    """One case of the run's JSON report, merged with its checks green after ``green`` seconds."""
    return {
        "key": key,
        "issue": "1" if key == "easy" else "2",
        "expected": expected,
        "actual": "merged",
        "passed": expected == "merged",
        "pick_to_pr": 10,
        "pr_to_green": green - 10,
        "green_to_merge": 10,
        "expected_reason": "",
        "actual_reason": "",
    }


def test_run_history_and_comparison_read_the_same_through_the_door(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC3: the texts and JSON below are what the commands printed before the door was there."""
    monkeypatch.setenv("DEVORG_ENGINE_SCRIPT", "script.toml")
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(scenario_cmd, "BOARD_FACTORY", lambda _repo: StandInBoard())
    monkeypatch.setattr(run_cmd, "COMMIT", lambda: "abc1234")
    monkeypatch.setattr(run_cmd, "CLOCK", lambda: 0.0)
    file = tmp_path / "scenario.toml"
    file.write_text(SCENARIO, encoding="utf-8")
    named = ("--repo", "me/test", "--file", str(file))

    monkeypatch.setattr(run_cmd, "LOOP_FACTORY", lambda: StandInRig(30))
    monkeypatch.setattr(run_cmd, "WATCH_FACTORY", lambda _repo: StandInRig(30))
    times = "pick->PR 10s, PR->green 20s, green->merge 10s"
    report = (
        "dev-org scenario: ran scenario two on me/test\n"
        f"  pass #1 easy: expected merged, actual merged | {times}\n"
        f"  FAIL #2 too-big: expected split, actual merged | {times}\n"
        "  1 of 2 cases passed\n"
    )
    assert _printed(capsys, *named) == (1, report)
    monkeypatch.setattr(run_cmd, "WATCH_FACTORY", lambda _repo: StandInRig(45))
    code, out = _printed(capsys, *named, "--json")
    cases = [_case("easy", "merged", 45), _case("too-big", "split", 45)]
    assert (code, json.loads(out)) == (1, {"scenario": "two", "cases": cases, "passed": 1, "total": 2})

    code, out = _printed(capsys, "--history", "--json")
    kept = json.loads(out)
    first, second = (record["started"] for record in kept)
    steps = {"outcome": "merged", "pick_to_pr": 10, "green_to_merge": 10}
    expected = {"easy": "merged", "too-big": "split"}
    assert (code, kept) == (
        0,
        [
            {
                "scenario": "two",
                "commit": "abc1234",
                "started": started,
                "cases": [
                    {"key": key, "expected": expected[key], "pr_to_green": green, **steps}
                    for key in ("easy", "too-big")
                ],
            }
            for started, green in ((first, 20), (second, 35))
        ],
    )
    history = (
        f"{first} two at abc1234: easy merged 10s/20s/10s; too-big merged 10s/20s/10s\n"
        f"{second} two at abc1234: easy merged 10s/35s/10s; too-big merged 10s/35s/10s\n"
    )
    assert _printed(capsys, "--history") == (0, history)

    change = "merged -> merged; pick to pull request +0s, pull request to green +15s, green to merge +0s"
    comparison = (
        f"dev-org scenario: two from {first} at abc1234 to {second} at abc1234\n"
        f"  easy: {change}\n"
        f"  too-big: {change}\n"
    )
    assert _printed(capsys, "--compare") == (0, comparison)
    code, out = _printed(capsys, "--compare", "--json")
    seconds = {"pick_to_pr": 0, "pr_to_green": 15, "green_to_merge": 0}
    outcomes = {"old_outcome": "merged", "new_outcome": "merged"}
    judged = {
        "easy": {"expected": "merged", "reached_earlier": True, "reached_newest": True, "worse": False},
        "too-big": {"expected": "split", "reached_earlier": False, "reached_newest": False, "worse": False},
    }
    assert (code, json.loads(out)) == (
        0,
        {
            "missing": "",
            "earlier": {"scenario": "two", "commit": "abc1234", "started": first},
            "newest": {"scenario": "two", "commit": "abc1234", "started": second},
            "changes": [
                {"key": key, **outcomes, "seconds": seconds, **judged[key]} for key in ("easy", "too-big")
            ],
            "worse": [],
            "added": [],
            "removed": [],
        },
    )
