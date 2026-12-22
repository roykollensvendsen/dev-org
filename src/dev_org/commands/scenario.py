"""The ``scenario`` command: reset a test project (issue #1347), or run its scenario (issue #1348)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.commands import scenario_run
from dev_org.core.scenario import ScenarioBoard, ScenarioError, load_scenario, reset
from dev_org.gateway.scenario_board import GhScenarioBoard

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

_PREFIX = "dev-org scenario:"

#: Builds the board adapter for a repository; tests put a stand-in here.
BOARD_FACTORY: Callable[[str], ScenarioBoard] = GhScenarioBoard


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
    repo = getattr(args, "scenario_repo", None) or ""
    file = getattr(args, "file", None) or ""
    if not repo or not file:
        _say(f"{_PREFIX} name the test project and the scenario: {action} --repo <owner/name> --file <file>")
        return 2
    if action == "run":
        return scenario_run.run_command(args, repo, file, BOARD_FACTORY)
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
    _say(f"  closed pull requests: {', '.join(report.closed_prs) or 'none'}")
    _say(f"  closed issues: {', '.join(report.closed_issues) or 'none'}")
    _say(f"  deleted branches: {', '.join(report.deleted_branches) or 'none'}")
    for case in loaded.cases:
        expected = f"{case.outcome} ({case.reason})" if case.reason else case.outcome
        _say(f"  filed issue #{report.filed[case.key]} {case.key}: expect {expected}")
    return 0
