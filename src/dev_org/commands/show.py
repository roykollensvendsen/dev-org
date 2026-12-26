"""The ``show`` command: one issue in full (CLI-R22).

This is the command's entry point alone. The facts are read by
:mod:`dev_org.commands.status.show_gather` and written as text by
:mod:`dev_org.commands.status.show_render`; this module picks the form the
arguments ask for and prints what the renderer returns.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import cli_shell
from dev_org.commands.status import show_backlog, show_gather, show_object, show_render
from dev_org.commands.status.show_gather import REPO

if TYPE_CHECKING:
    import argparse


def _json_show(args: argparse.Namespace) -> int:
    """BOARD-R41's ``show --json``: one ``dev-org.issue.v1`` object.

    A fact that cannot be known is ``null``; ``dev-org show 21`` (a pull
    request) and ``dev-org show 99`` (no issue) say so and exit with code 1.
    """
    number = str(cli_shell.issue_arg(getattr(args, "issue", "") or None, command="show"))
    repo = str(getattr(args, "repo", REPO))
    obj = show_object.issue_object(repo, number)
    if obj is None:
        absent: dict[str, object] = {"schema": "dev-org.issue.v1", "issue": int(number), "exists": False}
        print(json.dumps(show_render.as_view(absent)))  # noqa: T201
        return 1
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
    try:
        shown = show_gather.gather(number, narrow=bool(getattr(args, "narrow", False)))
    except cli_shell.CliError as error:
        if error.code != cli_shell.Code.UNREACHABLE:
            raise
        for line in show_backlog.backlog_lines(number):
            cli_shell.result(line)
        return 0
    for line in show_render.render(shown):
        cli_shell.result(line)
    return 0


__all__ = ["show"]
