"""``dev-org scenario run``: reset, drive the scripted loop, print the report (issue #1348)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import gh_auth, service
from dev_org.checkout_staleness import checkout_head
from dev_org.core.scenario import ScenarioError, load_scenario
from dev_org.core.scenario_history import append_run, history_text, read_history, run_record
from dev_org.core.scenario_run import deadline, report_json, report_text, run
from dev_org.follow.trace import read_trace
from dev_org.gateway.scenario_watch import GhCaseWatch
from dev_org.loop_control import start as loop_start
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.core.scenario import ScenarioBoard
    from dev_org.core.scenario_run import CaseObservation, CaseRow, CaseWatch, ScenarioLoop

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


def attempts_ended(records: Iterable[Mapping[str, object]], number: str, since: datetime) -> int:
    """How many attempts on one issue have ended since ``since``, as the hub's trace tells it.

    GitHub shows nothing of an attempt that failed its local checks, so the
    trace is the one place that names every ending. Older endings are left
    out: they belong to another project's issue with the same number.
    """
    return len(
        {
            record["attempt_id"]
            for record in records
            if record.get("event_type") == "delivery.ended"
            and record.get("task_id") == f"t-GH-{number}"
            and record.get("attempt_id")
            and datetime.fromisoformat(str(record.get("occurred_at"))) >= since
        }
    )


class RigCaseWatch:
    """What GitHub says of an issue, with the ended attempts the hub's own trace holds."""

    def __init__(self, board: CaseWatch, trace: Path) -> None:
        """Watch through ``board``, counting the attempts ``trace`` sees end from now on."""
        self._board = board
        self._trace = trace
        self._since = datetime.now(UTC)
        self._ended: dict[str, int] = {}

    def observe(self, number: str) -> CaseObservation:
        """The issue as GitHub shows it; a merged one with its count of ended attempts."""
        seen = self._board.observe(number)
        if seen.outcome != "merged":
            return seen
        # The trace is long and a merge is final, so it is read once per issue.
        if number not in self._ended:
            self._ended[number] = attempts_ended(read_trace(self._trace), number, self._since)
        return replace(seen, attempts_ended=self._ended[number])


def gh_case_watch(repo: str) -> CaseWatch:
    """The watch for ``repo``: ``gh`` reading as the GitHub App (issue #1679), and the hub's trace."""
    return RigCaseWatch(GhCaseWatch(repo, gh_auth.run_gh), Path(service.CONFIG_DIR) / "follow.jsonl")


#: Builds the loop and the watch for a repository; tests put stand-ins here.
LOOP_FACTORY: Callable[[], ScenarioLoop] = ScriptedLoop
WATCH_FACTORY: Callable[[str], CaseWatch] = gh_case_watch
CLOCK: Callable[[], float] = time.monotonic
#: The commit dev-org runs from, kept with each run in the history.
COMMIT: Callable[[], str | None] = checkout_head


def show_history(args: argparse.Namespace) -> int:
    """Print the kept runs oldest first, as text lines or one JSON list (issue #3315)."""
    kept = read_history(forms.scenario_history_path())
    for warning in kept.warnings:
        sys.stderr.write(f"{_PREFIX} warning: {warning}\n")
    if getattr(args, "json", False):
        sys.stdout.write(json.dumps(kept.runs) + "\n")
    elif not kept.runs:
        sys.stdout.write(f"{_PREFIX} no scenario run has been kept yet\n")
    else:
        sys.stdout.write("".join(f"{history_text(record)}\n" for record in kept.runs))
    return 0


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
    started = datetime.now(UTC).isoformat(timespec="seconds")
    try:
        rows = run(board(repo), loaded, LOOP_FACTORY(), WATCH_FACTORY(repo), deadline(limit, CLOCK))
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
