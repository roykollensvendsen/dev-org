"""The ``show`` command: one issue, every board-owned field (BOARD-R41).

``dev-org show <issue>`` prints one issue as the board holds it: its type,
labels, priority, epic, milestone, closed state, form, board card, the
newest split proposal and, on an epic, its children and progress. With
``--json`` it prints one ``dev-org.issue.v1`` object with the common
fields the command-line page owns and the board-owned fields of BOARD-R41.
A fact that cannot be known is ``null``; ``dev-org show 21`` (a pull
request) and ``dev-org show 99`` (no issue) say so and exit with code 1.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING

from dev_org import cli_shell, service
from dev_org.core.show import show_object

if TYPE_CHECKING:
    import argparse

    from dev_org.gateway.local import LocalBoardAdapter


def _now() -> datetime:
    """The moment the view is read, in UTC (CLI-R36)."""
    return datetime.now().astimezone()


def _board(repo: str) -> LocalBoardAdapter:
    """The local file-based board for ``--repo local:<dir>``.

    Reading an issue through the same contract the loop uses means the
    view never guesses: a ``local:`` repository has no GitHub surface, so
    the fields GitHub alone can know read ``null``/``[]`` and the command
    stays honest (BOARD-R41: a fact that cannot be known is null).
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
        msg = "no GitHub App credentials are set up here"
        raise cli_shell.unreachable(
            "the GitHub board cannot be read",
            why=msg,
            next_step="dev-org doctor",
        )
    adapter: GitHubAdapter = GitHubAdapter(app_id=int(app_id), private_key_path=service.PEM_FILE, repo=repo)
    try:
        return adapter.read_issue(number)
    except Exception as error:
        raise cli_shell.unreachable(
            "the board cannot be read", why=str(error), next_step="dev-org status"
        ) from error


def _rows(repo: str) -> list[dict[str, object]]:
    """Every issue the board holds, for an epic's children."""
    if not repo.startswith("local:"):
        return []
    try:
        return _board(repo).fetch_changes()
    except Exception:  # noqa: BLE001 - an epic without a readable board says so as null
        return []


def show(args: argparse.Namespace) -> int:
    """Show one issue as the board holds it (BOARD-R41).

    ``dev-org show 13`` prints the issue's board-owned fields; ``--json``
    prints one ``dev-org.issue.v1`` object with the common fields and the
    board-owned fields of BOARD-R41. A pull request (``dev-org show 21``)
    or a number with no issue (``dev-org show 99``) says so and exits with
    code 1.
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
    obj = show_object(row, issue=int(number), rows=_rows(repo))
    if getattr(args, "json", False):
        print(json.dumps(obj))  # noqa: T201
        return 0
    print(_human_view(number, obj))  # noqa: T201
    return 0


def _human_view(number: str, obj: dict[str, object]) -> str:
    """The issue's board-owned fields, one per line, for people."""
    lines = [f"#{number} {obj.get('title') or ''}".rstrip()]
    labels = obj.get("labels")
    label_text = ", ".join(str(label) for label in labels) if isinstance(labels, list) else ""
    fields = [
        ("type", obj.get("type")),
        ("labels", label_text),
        ("priority", obj.get("priority")),
        ("epic", f"#{obj['epic']}" if obj.get("epic") else None),
        ("milestone", obj.get("milestone")),
        ("closed_as", obj.get("closed_as")),
        ("marked_ready", obj.get("marked_ready")),
    ]
    for name, value in fields:
        if value not in (None, "", []):
            lines.append(f"  {name:<12} {value}")
    children = obj.get("children")
    if isinstance(children, dict):
        lines.append(
            f"  children     {children['done']} of {children['total']} done"
            f", {children['open']} open (cap {children['cap']})"
        )
    return "\n".join(lines) + "\n"


__all__ = ["show"]
