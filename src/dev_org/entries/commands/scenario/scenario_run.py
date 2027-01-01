"""``dev-org scenario run``: reset, drive the scripted loop, print the report (issue #1348)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.generation.scenarios.scenario_door import (
    CaseReading,
    ScenarioError,
    append_run,
    compare_newest,
    comparison_json,
    comparison_text,
    deadline,
    history_text,
    load_scenario,
    read_history,
    report_json,
    report_text,
    run,
    run_record,
)
from dev_org.foundation.state import forms
from dev_org.service.board import scenario_wiring
from dev_org.service.loop.checkout_staleness import checkout_head
from dev_org.service.loop.loop_control import start as loop_start
from dev_org.service.loop.loop_control import stop_loop

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.generation.scenarios.scenario_door import (
        CaseRow,
        CaseWatch,
        RunComparison,
        ScenarioBoard,
        ScenarioLoop,
    )
    from dev_org.service.loop.loop_control.start import AttemptParts

    #: Hands over the parts one look of the loop reads: the attempt parts,
    #: the start-up pause and the delivery run.
    OnceSeams = Callable[[], tuple[AttemptParts, Callable[[], str | None], Callable[..., int]]]

_PREFIX = "dev-org scenario:"

#: How long a run waits by default before an unfinished case counts as timed out.
DEFAULT_LIMIT_S = 1800.0


class ScriptedLoop:
    """The loop with the ``scripted`` engine, one ``start --once`` look at a time."""

    def __init__(self, seams: OnceSeams, pause: float = 5.0) -> None:
        """Take the loop's parts from ``seams`` at each look, and wait ``pause`` seconds between looks."""
        self.seams = seams
        self.pause = pause

    def look(self) -> None:
        """One look at the board, then a pause."""
        loop_start.start_once(argparse.Namespace(once=True, dry_run=False), *self.seams())
        time.sleep(self.pause)

    def stop(self) -> None:
        """Stop the loop."""
        stop_loop(argparse.Namespace(), by="dev-org scenario")


#: Builds the loop and the watch for a repository; the wiring builds the real
#: watch, and tests put stand-ins here. With no loop factory, the run drives
#: the scripted loop with the parts its caller hands over (issue #5089).
LOOP_FACTORY: Callable[[], ScenarioLoop] | None = None
WATCH_FACTORY: Callable[[str], CaseWatch] = scenario_wiring.case_watch
CLOCK: Callable[[], float] = time.monotonic
#: The commit dev-org runs from, kept with each run in the history.
COMMIT: Callable[[], str | None] = checkout_head


def only_reads_history(args: argparse.Namespace) -> bool:
    """Whether the kept runs are asked for; ``--compare`` alone must not start a run, which closes issues."""
    return bool(getattr(args, "history", False) or getattr(args, "compare", False))


def show_history(args: argparse.Namespace) -> int:
    """Print the kept runs oldest first, or with ``--compare`` what changed between the two newest."""
    kept = read_history(forms.scenario_history_path())
    for warning in kept.warnings:
        sys.stderr.write(f"{_PREFIX} warning: {warning}\n")
    if getattr(args, "compare", False):
        compared = compare_newest(kept.runs)
        _print_comparison(args, compared)
        return 1 if any(change.worse for change in compared.changes) else 0
    if getattr(args, "json", False):
        sys.stdout.write(json.dumps(kept.runs) + "\n")
    elif not kept.runs:
        sys.stdout.write(f"{_PREFIX} no scenario run has been kept yet\n")
    else:
        sys.stdout.write("".join(f"{history_text(record)}\n" for record in kept.runs))
    return 0


def _print_comparison(args: argparse.Namespace, compared: RunComparison) -> None:
    """Print what changed between two kept runs, or why nothing can be compared (issue #3580)."""
    earlier, newest = compared.pair.earlier, compared.pair.newest
    if getattr(args, "json", False):
        sys.stdout.write(json.dumps(comparison_json(compared)) + "\n")
    elif earlier is None or newest is None:
        sys.stdout.write(f"{_PREFIX} {compared.pair.missing}\n")
    else:
        sys.stdout.write(
            f"{_PREFIX} {newest['scenario']} from {earlier['started']} at {earlier['commit']}"
            f" to {newest['started']} at {newest['commit']}\n"
        )
        sys.stdout.write("".join(f"  {line}\n" for line in comparison_text(compared)))


def run_command(
    args: argparse.Namespace, repo: str, file: str, board: Callable[[str], ScenarioBoard], seams: OnceSeams
) -> int:
    """Run the scenario on ``repo`` and print one row per case, as text or JSON; ``seams`` feeds the loop."""
    if not os.environ.get("DEVORG_ENGINE_SCRIPT") and LOOP_FACTORY is None:
        sys.stdout.write(f"{_PREFIX} run needs the scripted engine: set DEVORG_ENGINE_SCRIPT\n")
        return 2
    try:
        loaded = load_scenario(Path(file))
    except ScenarioError as error:
        sys.stdout.write(f"{_PREFIX} {error}\n")
        return 1
    limit = float(getattr(args, "limit", None) or DEFAULT_LIMIT_S)
    started = datetime.now(UTC).isoformat(timespec="seconds")
    try:
        loop = LOOP_FACTORY() if LOOP_FACTORY else ScriptedLoop(seams)
        reading = CaseReading(WATCH_FACTORY(repo), scenario_wiring.case_notes())
        rows = run(board(repo), loaded, loop, reading, deadline(limit, CLOCK))
    except RuntimeError as error:
        sys.stdout.write(f"{_PREFIX} run of {repo} stopped: {error}\n")
        return 1
    append_run(forms.scenario_history_path(), run_record(loaded.name, COMMIT() or "unknown", started, rows))
    _print_report(args, loaded.name, repo, rows)
    return 0 if all(row.passed for row in rows) else 1


def _print_report(args: argparse.Namespace, name: str, repo: str, rows: list[CaseRow]) -> None:
    """Print the run's report, as text or as one JSON object."""
    if getattr(args, "json", False):
        sys.stdout.write(json.dumps({"scenario": name, **report_json(rows)}) + "\n")
    else:
        sys.stdout.write(f"{_PREFIX} ran scenario {name} on {repo}\n")
        sys.stdout.write("".join(f"  {line}\n" for line in report_text(rows)))
