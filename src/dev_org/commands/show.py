"""The ``show`` command: one issue in full (CLI-R22).

``show`` prints the issue — its mark, number and title — then the read
line, then the rows in the order the command-line page fixes: ``state``
first and ``you`` last, ``waits`` while it waits, ``ready`` before the
first attempt, the attempt's own rows from the first attempt, and
``latest`` while it runs or is quiet. A row with no answer yet says so
in words: ``not reported yet``, ``unknown``, ``none yet``, ``not run
yet`` — never a blank and never a zero that was never measured.

The facts come from the board and the durable log through the seams
below, so the view reads them the same way in production and in a test.
This module is the entry point only: the facts are gathered into plain
data by :mod:`dev_org.commands.status.show_gather`, and turned into text
by :mod:`dev_org.commands.status.show_render`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view, gh_auth, service
from dev_org.commands.ready_check import _read_one_issue
from dev_org.commands.status.show_gather import (
    ATTEMPT_LIMIT,
    REPO,
    Blocker,
    Facts,
    _board_row,
    _board_rows,
    _facts,
    _issue_cost_line,
    _Page,
    _pull_request_member,
    _task_of,
)
from dev_org.commands.status.show_render import (
    _as_view,
    _cost_line,
    _human_view,
    _rows,
    _state_of,
    _title_lines,
)
from dev_org.core import board as board_core
from dev_org.core.show import show_object

if TYPE_CHECKING:
    import argparse

    from dev_org.core.board import BoardIssue
    from dev_org.state.store import Store


# --------------------------------------------------------------------------
# The seams: the board, the log, the clock. A test replaces each.
# --------------------------------------------------------------------------


def _now() -> datetime:
    """The moment the view is read, in local time."""
    return datetime.now().astimezone()


def _issue(repo: str, number: str) -> BoardIssue | None:
    """One issue as the selector sees it, or None when the board knows none.

    A reader that failed is not an issue that is absent (CLI-R8): when the
    read comes up empty, one REST call tells the two apart, so a rate limit
    or a lost board never reads as "no such issue".
    """
    try:
        issue = _read_one_issue(repo, number)
    except Exception as error:
        raise cli_shell.unreachable(
            "the board cannot be read", why=str(error), next_step="dev-org status"
        ) from error
    if issue is not None:
        return issue
    if _issue_is_known(repo, number):
        raise cli_shell.unreachable(
            "the board cannot be read",
            why=f"issue #{number} could not be read",
            next_step="dev-org status",
        )
    return None


def _issue_is_known(repo: str, number: str) -> bool:
    """Whether the repository's REST endpoint knows the issue.

    True unless GitHub answers a true 404: a timeout, a rate limit or any
    other failure leaves the issue's presence unknown, and an unknown
    presence is never reported as an absence.
    """
    gh = shutil.which("gh")
    if gh is None:
        return True
    try:
        probe = gh_auth.run_gh(
            [gh, "api", f"repos/{repo}/issues/{number}", "--jq", ".number"], repo=repo, timeout=15
        )
    except OSError, subprocess.TimeoutExpired:
        return True
    if probe.returncode == 0:
        return True
    return "404" not in probe.stderr


def _store() -> Store | None:
    """The durable log, read-only, or None when it cannot be reached."""
    try:
        return service._durable_store(read_only=True)
    except Exception:  # noqa: BLE001 - any failure here is one answer: no log facts
        return None


# --------------------------------------------------------------------------
# The command
# --------------------------------------------------------------------------


def _json_show(args: argparse.Namespace) -> int:
    """BOARD-R41's ``show --json``: one ``dev-org.issue.v1`` object.

    Reuses the CLI-R22 board read for the rows' facts, but the board-owned
    fields and the ``dev-org.issue.v1`` schema come from :mod:`core.show`
    (BOARD-R41), which ``--json`` alone carries. When the issue has a pull
    request, the object's ``pull_request`` member is the
    ``dev-org.pull-request.v1`` object of GIT-R26, drawn from the GitHub
    seam; a value dev-org could not read there is ``null`` or ``unknown``.
    A fact that cannot be known is ``null``; ``dev-org show 21`` (a pull
    request) and ``dev-org show 99`` (no issue) say so and exit with code 1.
    """
    number = str(cli_shell.issue_arg(getattr(args, "issue", "") or None, command="show"))
    repo = str(getattr(args, "repo", REPO))
    row = _board_row(repo, number)
    if row is None:
        absent = {"schema": "dev-org.issue.v1", "issue": int(number), "exists": False}
        print(json.dumps(_as_view(absent)))  # noqa: T201
        return 1
    obj = show_object(row, issue=int(number), rows=_board_rows(repo))
    pr = _pull_request_member(int(number))
    if pr is not None:
        obj["pull_request"] = pr
    print(json.dumps(_as_view(obj)))  # noqa: T201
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
        row = _board_row(repo, number)
        if row is None:
            raise cli_shell.no_such_issue(
                f"#{number} does not exist",
                why="GitHub knows no issue with that number",
                next_step="dev-org status",
            )
        obj = show_object(row, issue=int(number), rows=_board_rows(repo))
        print(_human_view(number, obj))  # noqa: T201
        return 0
    issue = _issue(REPO, number)
    if issue is None:
        raise cli_shell.no_such_issue(
            f"{REPO} has no issue #{number}",
            why="GitHub knows no issue with that number",
            next_step="dev-org status",
        )
    page = _Page(
        now=_now(),
        width=cli_view.view_width(narrow=bool(getattr(args, "narrow", False))),
        ascii_marks=cli_view.ascii_marks(),
        store=_store(),
    )
    facts = _facts(page.store, number)
    state = _state_of(issue, facts, page)

    lines = _title_lines(issue, state, page)
    lines.extend(cli_view.wrap(cli_view.read_line(REPO, page.now), page.width))
    lines.append("")
    lines.extend(_rows(issue, facts, page, _blocker(issue, state, page)))
    for line in lines:
        cli_shell.result(line)
    return 0


def _blocker(issue: BoardIssue, state: str, page: _Page) -> Blocker | None:
    """The issue a waiting issue waits for, read through the seams, or None.

    Only a ``waiting`` issue with an open dependency shows the ``waits``
    row, so only then is the lowest-numbered blocker read.
    """
    blockers = board_core.open_dependencies(issue)
    if state != "waiting" or not blockers:
        return None
    number = min(blockers, key=int)
    blocker = _issue(page.repo, number)
    if blocker is None:
        return Blocker(number=number)
    return Blocker(number=number, issue=blocker, facts=_facts(page.store, number))


__all__ = [
    "ATTEMPT_LIMIT",
    "REPO",
    "Facts",
    "_Page",
    "_board_row",
    "_board_rows",
    "_cost_line",
    "_issue",
    "_issue_cost_line",
    "_pull_request_member",
    "_state_of",
    "_task_of",
    "_title_lines",
    "show",
]
