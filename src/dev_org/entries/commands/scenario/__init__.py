"""The ``scenario`` command: reset a test project (issue #1347), or run its scenario (issue #1348)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.generation.scenarios.scenario_door import (
    ResetReport,
    Scenario,
    ScenarioBoard,
    ScenarioError,
    load_scenario,
    reset,
)
from dev_org.entries.commands.scenario import scenario_run
from dev_org.entries.commands.work import loop_once
from dev_org.service.board import scenario_wiring

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

_PREFIX = "dev-org scenario:"

#: Builds the board for a repository; the wiring builds the real one, and
#: tests put a stand-in here.
BOARD_FACTORY: Callable[[str], ScenarioBoard] = scenario_wiring.scenario_board


def _say(line: str) -> None:
    """Print one line of the command's report."""
    sys.stdout.write(line + "\n")


def scenario(args: argparse.Namespace) -> int:
    """Run ``dev-org scenario reset --repo R --file F``.

    Reset closes the test project's open pull requests and issues, deletes
    its ``devorg/`` branches, and files the scenario's issues again. Both
    ``--repo`` and ``--file`` must be given: reset closes everything open in
    the repository, so it never falls back to the hub's own project. A
    project that lacks a prepared change is refused before anything is closed.
    """
    action = getattr(args, "action", None) or "reset"
    if action not in {"reset", "run"}:
        _say(f"{_PREFIX} unknown action {action!r}; the actions are reset and run")
        return 2
    if action == "run" and scenario_run.only_reads_history(args):
        return scenario_run.show_history(args)
    repo = getattr(args, "scenario_repo", None) or ""
    file = getattr(args, "file", None) or ""
    if not repo or not file:
        _say(f"{_PREFIX} name the test project and the scenario: {action} --repo <owner/name> --file <file>")
        return 2
    if action == "run":
        return scenario_run.run_command(args, repo, file, BOARD_FACTORY, loop_once.once_seams)
    return _reset(repo, file)


def _reset(repo: str, file: str) -> int:
    """Read the scenario file, reset the test project to it, and print how that ended."""
    try:
        loaded = load_scenario(Path(file))
    except ScenarioError as error:
        _say(f"{_PREFIX} {error}")
        return 1
    try:
        report = reset(BOARD_FACTORY(repo), loaded)
    except RuntimeError as error:
        _say(f"{_PREFIX} reset of {repo} stopped: {error}")
        return 1
    _say(f"{_PREFIX} reset {repo} to scenario {loaded.name}")
    _say_report(loaded, report)
    return 0


def _say_report(loaded: Scenario, report: ResetReport) -> None:
    """Print what reset closed, deleted and filed, with the outcome each issue should reach."""
    _say(f"  closed pull requests: {_listed(report.closed_prs)}")
    _say(f"  closed issues: {_listed(report.closed_issues)}")
    _say(f"  deleted branches: {_listed(report.deleted_branches)}")
    for case in loaded.cases:
        expected = f"{case.outcome} ({case.reason})" if case.reason else case.outcome
        _say(f"  filed issue #{report.filed[case.key]} {case.key}: expect {expected}")


def _listed(names: list[str]) -> str:
    """The names on one line, or ``none``."""
    return ", ".join(names) or "none"
