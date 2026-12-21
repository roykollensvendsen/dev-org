"""``dev-org scenario run``: reset, drive the scripted loop, print the report (issue #1348)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import gh_auth, service
from dev_org.core.scenario import ScenarioError, load_scenario
from dev_org.core.scenario_run import deadline, report_json, report_text, run
from dev_org.gateway.scenario_watch import GhCaseWatch
from dev_org.loop_control import start as loop_start

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.scenario import ScenarioBoard
    from dev_org.core.scenario_run import CaseWatch, ScenarioLoop

_PREFIX = "dev-org scenario:"

#: How long a run waits by default before an unfinished case counts as timed out.
DEFAULT_LIMIT_S = 1800.0


class ScriptedLoop:
    """The loop with the ``scripted`` engine, one ``start --once`` look at a time."""

    def __init__(self, pause: float = 5.0) -> None:
        """Wait ``pause`` seconds between looks."""
        self.pause = pause

    def look(self) -> None:
        """One look at the board, then a pause."""
        loop_start.start_once(argparse.Namespace(once=True, dry_run=False), service, service.ATTEMPT_PARTS)
        time.sleep(self.pause)

    def stop(self) -> None:
        """Stop the loop."""
        service.stop_loop(argparse.Namespace())


def gh_case_watch(repo: str) -> CaseWatch:
    """The ``gh`` watch for ``repo``, reading as the GitHub App (issue #1679)."""
    return GhCaseWatch(repo, gh_auth.run_gh)


#: Builds the loop and the watch for a repository; tests put stand-ins here.
LOOP_FACTORY: Callable[[], ScenarioLoop] = ScriptedLoop
WATCH_FACTORY: Callable[[str], CaseWatch] = gh_case_watch
CLOCK: Callable[[], float] = time.monotonic


def run_command(args: argparse.Namespace, repo: str, file: str, board: Callable[[str], ScenarioBoard]) -> int:
    """Run the scenario on ``repo`` and print one row per case, as text or JSON."""
    if not os.environ.get("DEVORG_ENGINE_SCRIPT") and LOOP_FACTORY is ScriptedLoop:
        sys.stdout.write(f"{_PREFIX} run needs the scripted engine: set DEVORG_ENGINE_SCRIPT\n")
        return 2
    try:
        loaded = load_scenario(Path(file))
    except ScenarioError as error:
        sys.stdout.write(f"{_PREFIX} {error}\n")
        return 1
    limit = float(getattr(args, "limit", None) or DEFAULT_LIMIT_S)
    try:
        rows = run(board(repo), loaded, LOOP_FACTORY(), WATCH_FACTORY(repo), deadline(limit, CLOCK))
    except RuntimeError as error:
        sys.stdout.write(f"{_PREFIX} run of {repo} stopped: {error}\n")
        return 1
    if getattr(args, "json", False):
        sys.stdout.write(json.dumps({"scenario": loaded.name, **report_json(rows)}) + "\n")
    else:
        sys.stdout.write(f"{_PREFIX} ran scenario {loaded.name} on {repo}\n")
        sys.stdout.write("".join(f"  {line}\n" for line in report_text(rows)))
    return 0 if all(row.passed for row in rows) else 1
