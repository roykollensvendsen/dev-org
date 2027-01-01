"""The ``iteration`` command: print one iteration's report (GEN-R6).

An iteration is the GitHub milestone named ``Iteration <n>`` (BOARD-R26).
``dev-org iteration report <n>`` reads that milestone's issues from the
board and their events from the log, builds the report the core gathers,
and prints its text, followed by the share of deliveries that ended
partial for two and for three criteria (BOARD-R26). It writes nothing: closing the iteration, with its
pull request and its tag, is a later step.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.observe.report.report_door import (
    SLICE_DONE,
    SLICE_MOVED_OUT,
    IterationSources,
    LogError,
    SliceStatus,
    build_iteration_report,
    build_report,
    delivery_outcomes,
    render,
)
from dev_org.entries.cli import cli_shell
from dev_org.foundation.support import hub_repo
from dev_org.service.journal.sinks.records import log_store

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.core.observe.report.report_door import LogRecord, MilestoneBoard


def milestone_title(iteration: int) -> str:
    """The milestone an iteration is (BOARD-R26)."""
    return f"Iteration {iteration}"


def iteration(args: argparse.Namespace, *, open_board: Callable[[str], MilestoneBoard]) -> int:
    """Print the report of one iteration, read from the board and the log.

    ``dev-org iteration report <n>`` prints the report text of milestone
    ``Iteration <n>``. It exits 1 when the milestone holds no issue, and 3
    when the board or the log cannot be read. ``open_board`` opens the board
    of a repository; the caller chooses the adapter (ADR-DEV-012).
    """
    number = _number(args)
    repo = str(getattr(args, "repo", None) or hub_repo.hub_repository())
    title = milestone_title(number)
    try:
        issues = open_board(repo).milestone_issues(title)
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        raise cli_shell.unreachable(
            "the board cannot be read", why=str(error)[:200], next_step="dev-org doctor"
        ) from None
    if not issues:
        raise cli_shell.failed(
            f"no such iteration: milestone {title!r} holds no issue",
            why=f"an iteration is the milestone named {title!r} on {repo}",
            next_step="dev-org iteration report <n>",
        )
    try:
        records = _read_log()
    except LogError as error:
        raise cli_shell.unreachable("the log cannot be read", why=str(error)[:200]) from None
    cli_shell.result(report_text(number, issues=issues, records=records).rstrip("\n"))
    return int(cli_shell.Exit.OK)


def report_text(number: int, *, issues: Iterable[Mapping[str, object]], records: Iterable[LogRecord]) -> str:
    """The printed report of iteration ``number`` from its issues and the log.

    After the report comes the share of deliveries that ended partial, for
    issues with two criteria and for those with three (BOARD-R26).
    """
    issues = tuple(issues)
    slices = tuple(SliceStatus(issue=int(str(item["number"])), state=slice_state(item)) for item in issues)
    wanted = {item.issue for item in slices}
    own = tuple(record for record in records if record.issue in wanted)
    title = milestone_title(number)
    sources = IterationSources(iteration=number, slices=slices, milestone=title, records=own)
    shares = build_iteration_report(delivery_outcomes(issues, own, title), title)
    return render(build_report(sources)).rstrip("\n") + "\n\n" + shares.render()


def slice_state(issue: Mapping[str, object]) -> str:
    """A closed issue is done, unless it was closed as not planned (moved out)."""
    if issue.get("state") != "closed":
        return "open"
    return SLICE_MOVED_OUT if issue.get("state_reason") == "not_planned" else SLICE_DONE


def _number(args: argparse.Namespace) -> int:
    """The iteration number, or a usage error that says how to give one."""
    raw = str(getattr(args, "number", None) or "").strip()
    if not raw.isdigit():
        raise cli_shell.usage(
            "say which iteration: dev-org iteration report <n>",
            why="the iteration is the number of its milestone, as in Iteration 3",
            next_step="dev-org iteration --help",
        )
    return int(raw)


def _read_log() -> list[LogRecord]:
    """Every record of the durable log."""
    return log_store().read_all()
