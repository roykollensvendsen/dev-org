"""The ``show`` command: one issue in full (CLI-R22).

This is the command's entry point. The facts are read by
:mod:`dev_org.commands.status.show_gather` and written as text by
:mod:`dev_org.commands.status.show_render`; this module picks the form the
arguments ask for and prints what the renderer returns.

When the board cannot be read, ``--json`` reads the issue from dev-org's own
stored backlog, the backlog graph, where a closed issue stays as history
(issue #5266). Its ``read`` line says so and when the graph was last filled
(CLI-R17); an issue the graph lacks could not be read, never absent (CLI-R8).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import board_wiring, cli_errors, cli_shell
from dev_org.commands import durable_store, show_kept_pull
from dev_org.commands.status import show_gather, show_object, show_render
from dev_org.commands.status.show_gather import REPO
from dev_org.core import show as core_show
from dev_org.core.backlog_graph import issue_lookup
from dev_org.core.backlog_graph.graph import BacklogGraph
from dev_org.hub_store import UNREACHABLE
from dev_org.state.models import GITHUB_TRACKER

if TYPE_CHECKING:
    import argparse
    from datetime import datetime

    from dev_org.state.models import BacklogTask
    from dev_org.state.store import BacklogStore

#: What reading the stored backlog raises when its database is lost or errs.
_STORE_FAILURES = (*UNREACHABLE, RuntimeError, ValueError)


def _backlog_store() -> BacklogStore | None:
    """The stored backlog, read-only, or None when it cannot be reached; a test replaces it."""
    return durable_store.open_store(read_only=True)


def _read_graph(store: BacklogStore) -> tuple[BacklogGraph, datetime | None] | None:
    """The graph and when it was last filled, or None when the store fails mid-read."""
    try:
        return BacklogGraph.read(store), issue_lookup.last_filled(store.backlog_changes())
    except _STORE_FAILURES:
        return None


def _board_or_graph(repo: str, number: str) -> tuple[dict[str, object] | None, bool]:
    """The issue's object from the board, or from the graph when the board cannot be read.

    The flag is True when the graph answered. A local board is never read
    from the graph, and an error other than an unreachable board stands.
    """
    try:
        return show_object.issue_object(repo, number), False
    except cli_shell.CliError as error:
        if error.exit != cli_errors.Exit.UNREACHABLE or repo.startswith("local:"):
            raise
        return _graph_object(number, why=error.why), True


def _graph_object(number: str, *, why: str | None) -> dict[str, object]:
    """The issue's ``dev-org.issue.v1`` object from the backlog graph, with its read line.

    ``why`` is why GitHub could not be read. Raises the unreachable error
    when the graph cannot be read or does not hold the issue.
    """
    store = _backlog_store()
    read = _read_graph(store) if store is not None else None
    if read is None:
        raise _unread(number, why, "the backlog graph cannot be read either")
    graph, filled = read
    task = issue_lookup.task_of_issue(graph, int(number), tracker=GITHUB_TRACKER)
    if task is None:
        raise _unread(number, why, "the backlog graph does not hold it")
    state = "open" if graph.is_open(task.id) else "closed"
    obj = core_show.show_object(_row(task, state), issue=int(number), rows=[])
    obj.update(title=task.title, state=state, read=_read_line(filled))
    return obj


def _row(task: BacklogTask, state: str) -> dict[str, object]:
    """The task in the shape a board row has, so the object reads it as it reads GitHub's."""
    ended = task.history.ended if task.history is not None else ""
    return {"title": task.title, "body": task.text, "labels": task.labels, "state": state, "closed_as": ended}


def _read_line(filled: datetime | None) -> str:
    """Where the answer came from, and when the graph was last filled."""
    when = filled.isoformat() if filled is not None else "at an unknown time"
    return f"read from the backlog graph, last filled {when}, not from GitHub"


def _unread(number: str, why: str | None, graph: str) -> cli_shell.CliError:
    """The error for an issue neither GitHub nor the graph could give: could not be read."""
    cause = f"GitHub cannot be read ({why}) and {graph}" if why else f"GitHub cannot be read and {graph}"
    return cli_shell.unreachable(f"issue #{number} could not be read", why=cause, next_step="dev-org status")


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
    fields, log_lost = show_object.log_fields(number)
    obj.update(fields)
    print(json.dumps(show_render.as_view(obj)))  # noqa: T201
    return 3 if log_lost else 0


def show(args: argparse.Namespace) -> int:
    """One issue: state, attempts, pull request, checks, what it waits for.

    ``dev-org show <issue>`` prints the issue — mark, number and title —
    the read line, then the rows in the page's order: state first, you
    last, waits while it waits, ready before the first attempt, the
    attempt's own rows from the first attempt, and latest while it runs
    or is quiet. A row with no answer yet says so in words. It changes
    nothing; an unknown issue is the error of CLI-E13 with exit 1. When the
    durable log cannot be read it still prints what the board gives, under
    the banner ``status`` shows, and exits 3 (CLI-R18).
    ``--json`` prints the issue as ``dev-org.issue.v1`` (BOARD-R41).
    """
    if getattr(args, "json", False):
        return _json_show(args)
    number = str(cli_shell.issue_arg(getattr(args, "issue", None), command="show"))
    repo = str(getattr(args, "repo", REPO))
    if repo.startswith("local:"):
        print(show_render.human_view(number, show_object.local_object(repo, number)))  # noqa: T201
        return 0
    shown = show_gather.gather(number, narrow=bool(getattr(args, "narrow", False)))
    for line in show_render.render(shown):
        cli_shell.result(line)
    return 3 if shown.log_lost else 0


__all__ = ["show"]
