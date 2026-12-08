"""The ``show`` command: one issue, and its delivery pull request.

``dev-org show <issue>`` prints one issue as the board holds it, and with
``--json`` one object that carries the issue's fields and its
``pull_request`` in the ``dev-org.pull-request.v1`` shape (GIT-R26): who
opened it, its state, and the merge's actor and time. A fact that cannot
be known is ``null``, never a guess; an issue GitHub knows no PR for still
yields a stable ``pull_request`` object whose ``exists`` is False. A
number with no issue says so and exits with code 1.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import cli_shell, service
from dev_org.core.show import PullRequestSource, pull_request_object

if TYPE_CHECKING:
    import argparse

    from dev_org.gateway.local import LocalBoardAdapter


def _board(repo: str) -> LocalBoardAdapter:
    """The local file-based board for ``--repo local:<dir>``.

    Reading an issue through the same contract the loop uses means the view
    never guesses: a ``local:`` repository has no GitHub surface, so the
    pull request reads ``null``/``exists: False`` and the command stays
    honest (GIT-R26: a fact that cannot be known is null).
    """
    directory = repo.removeprefix("local:")
    from dev_org.gateway.local import LocalBoard, LocalBoardAdapter  # noqa: PLC0415 - composition edge

    return LocalBoardAdapter(board=LocalBoard(directory))


def _row(repo: str, number: str) -> dict[str, object] | None:
    """The issue as the board holds it, or None when it does not exist."""
    if repo.startswith("local:"):
        try:
            return _board(repo).read_issue(number)
        except KeyError:
            return None
    from dev_org.gateway.github import GitHubAdapter  # noqa: PLC0415 - composition edge

    app_id = service._read_key("GITHUB_APP_ID")
    if not app_id or not service.PEM_FILE.exists():
        raise cli_shell.unreachable(
            "the GitHub board cannot be read",
            why="no GitHub App credentials are set up here",
            next_step="dev-org doctor",
        )
    adapter: GitHubAdapter = GitHubAdapter(app_id=int(app_id), private_key_path=service.PEM_FILE, repo=repo)
    try:
        return adapter.read_issue(number)
    except Exception as error:
        raise cli_shell.unreachable(
            "the board cannot be read", why=str(error), next_step="dev-org status"
        ) from error


def _pull_request_source(repo: str) -> PullRequestSource:
    """The GitHub adapter (also the pull-request reader), or a null reader.

    A repository with no GitHub surface -- a ``local:`` board, or an
    operator shell without the app credentials -- reads its pull request
    through a null reader, so the command reports every value as unreadable
    (null, exists False), never as a guess (GIT-R26).
    """
    if repo.startswith("local:"):
        return _NullSource()
    app_id = service._read_key("GITHUB_APP_ID")
    if not app_id or not service.PEM_FILE.exists():
        return _NullSource()
    from dev_org.gateway.github import GitHubAdapter  # noqa: PLC0415 - composition edge

    return GitHubAdapter(app_id=int(app_id), private_key_path=service.PEM_FILE, repo=repo)


def show(args: argparse.Namespace) -> int:
    """Show one issue and its delivery pull request (GIT-R26).

    The human view prints the issue's title, state and labels, then the pull
    request's number, branch and state when one exists. ``--json`` prints one
    object carrying the issue's fields and its ``pull_request`` in the
    ``dev-org.pull-request.v1`` shape: null for a value that cannot be known,
    ``exists: False`` for an issue with no delivery pull request. A number
    with no issue says so and exits with code 1.
    """
    number = str(cli_shell.issue_arg(getattr(args, "issue", "") or None, command="show"))
    repo = str(getattr(args, "repo", "roykollensvendsen/dev-org"))
    row = _row(repo, number)
    if row is None:
        if getattr(args, "json", False):
            print(json.dumps({"schema": "dev-org.issue.v1", "issue": int(number), "exists": False}))  # noqa: T201
            return 1
        raise cli_shell.no_such_issue(
            f"#{number} does not exist",
            why="GitHub knows no issue with that number",
            next_step="dev-org status",
        )
    pull_request = pull_request_object(_pull_request_source(repo), number)
    if getattr(args, "json", False):
        obj: dict[str, object] = {
            "schema": "dev-org.issue.v1",
            "issue": int(number),
            "title": row.get("title"),
            "state": row.get("state"),
            "pull_request": pull_request,
        }
        print(json.dumps(obj))  # noqa: T201
        return 0
    print(_human_view(number, row, pull_request))  # noqa: T201
    return 0


class _NullSource:
    """A pull-request reader that answers nothing readable."""

    def pull_request_v1(self, external_id: str) -> dict[str, object] | None:
        del external_id
        return None


def _human_view(number: str, row: dict[str, object], pull_request: dict[str, object] | None) -> str:
    """The issue and its pull request, one fact per line, for people."""
    lines = [f"#{number} {row.get('title') or ''}".rstrip()]
    state = row.get("state")
    if state not in (None, ""):
        lines.append(f"  state        {state}")
    labels = row.get("labels")
    if isinstance(labels, list) and labels:
        lines.append(f"  labels       {', '.join(str(label) for label in labels)}")
    if pull_request is not None and pull_request.get("exists"):
        number_pr = pull_request.get("number")
        lines.append(
            f"  pull request #{number_pr}" if number_pr is not None else "  pull request (no number readable)"
        )
        branch = pull_request.get("branch")
        if branch not in (None, ""):
            lines.append(f"  branch       {branch}")
        pr_state = pull_request.get("state")
        if pr_state not in (None, ""):
            lines.append(f"  pr state     {pr_state}")
    elif pull_request is not None:
        lines.append("  pull request (none)")
    return "\n".join(lines) + "\n"


__all__ = ["show"]
