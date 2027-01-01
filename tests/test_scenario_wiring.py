"""The scenario commands get their GitHub side from the wiring (issue #3552)."""

from __future__ import annotations

import json
import pathlib
from typing import TYPE_CHECKING

from tests.test_interfaces_import_no_adapter import adapter_imports

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.cli import build_parser
from dev_org.core.observe.quality.quality import measure
from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.entries.commands import scenario as scenario_cmd
from dev_org.entries.commands.scenario import scenario_run as run_cmd
from dev_org.model.contracts.adapter_contracts.scenario import CaseObservation
from dev_org.service import settings
from dev_org.service.board import scenario_wiring

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
COMMANDS = SRC / "entries" / "commands"
SCENARIO_ADAPTERS = ("dev_org.adapters.gateway.scenario.board", "dev_org.adapters.gateway.scenario.watch")

SCENARIO = """
name = "one"

[[case]]
key = "easy"
title = "An easy fix"
body = "Fix it."
outcome = "merged"
"""


class StandInBoard:
    """Stands in for the ``gh`` scenario board: an empty test project that files issues."""

    def __init__(self, repo: str) -> None:
        self.repo = repo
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


class StandInWatch:
    """Stands in for the ``gh`` case watch: every issue is merged at once."""

    def __init__(self, repo: str, run_gh: Callable[..., object]) -> None:
        self.repo = repo
        self.run_gh = run_gh

    def observe(self, number: str) -> CaseObservation:
        del number
        return CaseObservation(outcome="merged", picked=0, pr_opened=10, ci_green=30, merged=40)


class IdleLoop:
    """A loop that does nothing on a look."""

    def look(self) -> None:
        """Nothing to do."""

    def stop(self) -> None:
        """Nothing to stop."""


def test_the_scenario_commands_import_no_adapter() -> None:
    for name in ("scenario/__init__.py", "scenario/scenario_run.py"):
        assert adapter_imports(COMMANDS / name) == [], name
    assert not (COMMANDS / "scenario_wiring.py").exists()
    assert adapter_imports(SRC / "service" / "board" / "scenario_wiring.py")


def test_no_command_imports_the_scenario_adapters() -> None:
    """AC1: the building sits in the service layer, and no command names the two adapters."""
    assert quality_profile.CLEAN.layer_of("service.board.scenario_wiring") == "service"
    found = [
        f"{path.name}: {name}"
        for path in sorted(COMMANDS.rglob("*.py"))
        for name in adapter_imports(path)
        if name.startswith(SCENARIO_ADAPTERS)
    ]
    assert found == []


def test_the_measure_lists_no_shortcut_for_the_scenario_commands() -> None:
    """AC2: ``dev-org quality --json`` counts no shortcut in a scenario command."""
    doc = measure.measure(SRC, adapter=PythonAdapter())
    scenario = [m for m in doc["modules"] if m["module"].startswith("entries.commands.scenario")]
    assert {m["module"] for m in scenario} >= {
        "entries.commands.scenario",
        "entries.commands.scenario.scenario_run",
    }
    assert [line for m in scenario for line in m["shortcut_lines"]] == []
    wiring = [m for m in doc["modules"] if m["module"] == "service.board.scenario_wiring"]
    assert [m["layer"] for m in wiring] == ["service"]


def test_the_commands_take_their_board_and_watch_from_the_wiring() -> None:
    assert scenario_cmd.BOARD_FACTORY is scenario_wiring.scenario_board
    assert run_cmd.WATCH_FACTORY is scenario_wiring.case_watch


def test_one_case_runs_through_the_wiring_with_stand_ins_for_both_adapters(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    boards: list[StandInBoard] = []

    def board(repo: str) -> StandInBoard:
        boards.append(StandInBoard(repo))
        return boards[-1]

    monkeypatch.setattr(scenario_wiring, "GhScenarioBoard", board)
    monkeypatch.setattr(scenario_wiring, "GhCaseWatch", StandInWatch)
    monkeypatch.setattr(settings, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("DEVORG_ENGINE_SCRIPT", "script.toml")
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(run_cmd, "LOOP_FACTORY", IdleLoop)
    monkeypatch.setattr(run_cmd, "COMMIT", lambda: "abc1234")
    monkeypatch.setattr(run_cmd, "CLOCK", lambda: 0.0)
    file = tmp_path / "scenario.toml"
    file.write_text(SCENARIO, encoding="utf-8")
    argv = ["scenario", "run", "--repo", "me/test", "--file", str(file), "--json"]
    code = scenario_cmd.scenario(build_parser().parse_args(argv))
    report = json.loads(capsys.readouterr().out)
    assert code == 0
    assert [(case["key"], case["passed"]) for case in report["cases"]] == [("easy", True)]
    assert [(made.repo, len(made.filed)) for made in boards] == [("me/test", 1)]
