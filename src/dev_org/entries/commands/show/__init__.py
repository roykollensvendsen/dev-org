"""The ``show`` command: one issue in full (CLI-R22).

This is the command's entry point. The facts are read by
:mod:`dev_org.entries.commands.status.show_gather` and written as text by
:mod:`dev_org.entries.commands.status.show_render`; this module picks the form the
arguments ask for and prints what the renderer returns.

When the board cannot be read, both forms read the issue from dev-org's own
stored backlog, the backlog graph, where a closed issue stays as history
(issues #5266, #4743): :mod:`dev_org.entries.commands.show.show_backlog` reads
it and says where it came from (CLI-R17, CLI-R18); an issue the graph lacks
could not be read, never absent (CLI-R8).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.core.board.issues import show as core_show
from dev_org.entries.cli import cli_shell, durable_store
from dev_org.entries.commands.show import show_backlog, show_kept_pull
from dev_org.entries.commands.status import show_gather, show_object, show_render
from dev_org.entries.commands.status.show_gather import REPO
from dev_org.service.hosts import board_wiring
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    import argparse

    from dev_org.foundation.state.models import BacklogTask
    from dev_org.foundation.state.store import BacklogStore


def _backlog_store() -> BacklogStore | None:
    """The stored backlog, read-only, or None when it cannot be reached; a test replaces it."""
    return durable_store.open_store(read_only=True)


def _falls_to_graph(error: cli_shell.CliError, repo: str) -> bool:
    """Whether the board's error is one the backlog graph may answer: GitHub unreachable."""
    return error.exit == cli_errors.Exit.UNREACHABLE and not repo.startswith("local:")


def _board_or_graph(repo: str, number: str) -> tuple[dict[str, object] | None, bool]:
    """The issue's object from the board, or from the graph when the board cannot be read.

    The flag is True when the graph answered. A local board is never read
    from the graph, and an error other than an unreachable board stands.
    """
    try:
        return show_object.issue_object(repo, number), False
    except cli_shell.CliError as error:
        if not _falls_to_graph(error, repo):
            raise
        return _graph_object(number, why=error.why), True


def _graph_object(number: str, *, why: str | None) -> dict[str, object]:
    """The issue's ``dev-org.issue.v1`` object from the backlog graph, with its read line."""
    found = show_backlog.read_issue(_backlog_store(), number, why=why)
    state = found.state
    obj = core_show.show_object(_row(found.task, state), issue=int(number), rows=[])
    obj.update(title=found.task.title, state=state, read=show_backlog.read_line(found.filled))
    return obj


def _text_show(number: str, *, narrow: bool) -> list[str]:
    """The page of ``dev-org show <issue>``, from the backlog graph when the board is unreachable."""
    try:
        shown = show_gather.gather(number, narrow=narrow)
    except cli_shell.CliError as error:
        if not _falls_to_graph(error, REPO):
            raise
        found = show_backlog.read_issue(_backlog_store(), number, why=error.why)
        return show_backlog.text_lines(number, found)
    return show_render.render(shown)


def _row(task: BacklogTask, state: str) -> dict[str, object]:
    """The task in the shape a board row has, so the object reads it as it reads GitHub's."""
    ended = task.history.ended if task.history is not None else ""
    return {"title": task.title, "body": task.text, "labels": task.labels, "state": state, "closed_as": ended}


def _json_show(args: argparse.Namespace) -> int:
    """BOARD-R41's ``show --json``: one ``dev-org.issue.v1`` object.

    A fact that cannot be known is ``null``; ``dev-org show 21`` (a pull
    request) and ``dev-org show 99`` (no issue) say so and exit with code 1.
    """
    number = str(cli_shell.issue_arg(getattr(args, "issue", "") or None, command="show"))
    repo = str(getattr(args, "repo", REPO))
    obj, from_graph = _board_or_graph(repo, number)
    if obj is None:
        absent: dict[str, object] = {"schema": "dev-org.issue.v1", "issue": int(number), "exists": False}
        print(json.dumps(show_render.as_view(absent)))  # noqa: T201
        return 1
    if from_graph or board_wiring.show_pull_requests() is None:
        obj["pull_request"], obj["pull_request_read"] = show_kept_pull.kept_member(int(number))
    obj.update(show_object.claimed_fields(number))
    print(json.dumps(show_render.as_view(obj)))  # noqa: T201
    return 0


def show(args: argparse.Namespace) -> int:
    """One issue: state, attempts, pull request, checks, what it waits for.

    ``dev-org show <issue>`` prints the issue — mark, number and title —
    the read line, then the rows in the page's order: state first, you
    last, waits while it waits, ready before the first attempt, the
    attempt's own rows from the first attempt, and latest while it runs
    or is quiet. A row with no answer yet says so in words. It changes
    nothing; an unknown issue is the error of CLI-E13 with exit 1.
    ``--json`` prints the issue as ``dev-org.issue.v1`` (BOARD-R41).
    """
    if getattr(args, "json", False):
        return _json_show(args)
    number = str(cli_shell.issue_arg(getattr(args, "issue", None), command="show"))
    repo = str(getattr(args, "repo", REPO))
    if repo.startswith("local:"):
        print(show_render.human_view(number, show_object.local_object(repo, number)))  # noqa: T201
        return 0
    for line in _text_show(number, narrow=bool(getattr(args, "narrow", False))):
        cli_shell.result(line)
    return 0


__all__ = ["show"]
