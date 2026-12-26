"""The ``backlog`` command: look up an old entry, or compare the stored tasks with the board.

``dev-org backlog show <number>`` prints one entry from the newest backlog
backup in the state folder, saying whether it is an issue or a pull request
and which day's backup it came from. It reads the disk only and makes no call
to GitHub, so it answers while GitHub is down. ``--json`` prints the entry as
one document, in the shape the backup stores it (issue #4372).

``dev-org backlog diff`` reads the open issues from the board and names each
one whose task in dev-org's own store differs, with the fields that do. It
says so in one line when nothing differs; ``--json`` prints the same as one
``dev-org.task-diff.v1`` document (issue #4558). It also says since when the
two have agreed, from the comparison records the looks already wrote
(issue #4616).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from dev_org import board_wiring, cli_errors, cli_shell, hub_repo, hub_store
from dev_org.backlog import lookup
from dev_org.commands import durable_store
from dev_org.core.backlog_copy import CopyRecorder
from dev_org.core.task_diff import task_diff
from dev_org.core.task_diff_days import agreed_since_from_trace

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Iterable
    from datetime import datetime

    from dev_org.core.board import BoardIssue
    from dev_org.state.models import BacklogTask
    from dev_org.state.store import BacklogStore

    #: Finds the entry for a number, or raises the command's error for it.
    Finder = Callable[[int], tuple[dict[str, Any], lookup.Backup]]

#: The tracker a stored task's issue number is looked up under.
TRACKER = "github"

#: What a store that cannot be read, or holds a broken task, raises.
UNREADABLE_STORE: tuple[type[Exception], ...] = (*hub_store.UNREACHABLE, ValueError)


def backlog(args: argparse.Namespace) -> int:
    """Look up an old issue or pull request, or compare the stored tasks with the board.

    ``dev-org backlog show <number>`` prints the entry and says whether it is
    an issue or a pull request; ``--json`` prints it as one document, as the
    backup stores it. Nothing is asked of GitHub. A number the newest backup
    does not hold exits 1 and names that backup's date.

    ``dev-org backlog diff`` names each open issue whose stored task differs,
    and the fields that do; a board or a store it cannot read exits 3.
    """
    if getattr(args, "action", None) == "diff":
        return _diff(as_json=bool(getattr(args, "json", False)))
    return print_entry(args, command="backlog show", find=_find)


def _diff(*, as_json: bool) -> int:
    """Print how the stored tasks differ from the open issues, or why that cannot be read."""
    try:
        found = task_diff(_open_issues(), _stored_tasks(), tracker=TRACKER)
    except cli_shell.CliError as error:
        if as_json:
            return cli_shell.json_error(error)
        raise
    since = agreed_since_from_trace()
    if as_json:
        printed = [json.dumps(_document(found.document(), since), ensure_ascii=False)]
    else:
        printed = [*found.lines(), _agreed_line(since)]
    for line in printed:
        cli_shell.result(line)
    return int(cli_shell.Exit.OK)


def _document(document: dict[str, object], since: datetime | None) -> dict[str, object]:
    """The task-diff document with the agreement time as one new field (issue #4616)."""
    return {**document, "agreed_since": since.isoformat() if since else None}


def _agreed_line(since: datetime | None) -> str:
    """One line for people: when the agreement began, or that there is none to count."""
    if since is None:
        return "there is no agreement to count: no recent look found the stored tasks and the board alike"
    return f"every look has found the stored tasks and the board alike since {since.isoformat()}"


def _open_issues() -> list[BoardIssue]:
    """Every open issue on the hub's board, read as the loop reads it."""
    try:
        return board_wiring.fetch_open_issues(hub_repo.hub_repository())
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        raise cli_shell.unreachable(
            "the board cannot be read", why=str(error)[:200], next_step="dev-org doctor"
        ) from None


def _stored_tasks() -> list[BacklogTask]:
    """Every task dev-org's own store holds."""
    store: BacklogStore | None = durable_store.open_store(read_only=True)
    if store is None:
        raise cli_errors.log_unreadable()
    try:
        return store.all_backlog_tasks()
    except UNREADABLE_STORE as error:
        raise cli_shell.unreachable(
            "the stored tasks cannot be read", why=str(error)[:200], next_step="dev-org doctor"
        ) from None


def comparing(
    keep: Callable[[Iterable[BoardIssue]], None],
    store: BacklogStore,
    emit: Callable[[str, dict[str, object]], None],
) -> Callable[[list[BoardIssue]], None]:
    """The loop's board-keeping step, followed by the comparison that reports each difference."""
    record = CopyRecorder(store, emit, TRACKER, UNREADABLE_STORE)

    def step(issues: list[BoardIssue]) -> None:
        keep(issues)
        record(issues)

    return step


def print_entry(args: argparse.Namespace, *, command: str, find: Finder) -> int:
    """Print the entry ``find`` gives for the typed number, or the error it raises.

    Shared with ``dev-org lookup`` (issue #4377), which brings its own
    ``find`` that also checks the kind of task.
    """
    number = cli_shell.issue_arg(getattr(args, "number", None), command=command)
    as_json = bool(getattr(args, "json", False))
    try:
        entry, backup = find(number)
    except cli_shell.CliError as error:
        if as_json:
            return cli_shell.json_error(error)
        raise
    if as_json:
        cli_shell.result(json.dumps(entry, ensure_ascii=False))
    else:
        for line in lookup.describe(entry, backup):
            cli_shell.result(line)
    return int(cli_shell.Exit.OK)


def _find(number: int) -> tuple[dict[str, Any], lookup.Backup]:
    """The entry with ``number`` in the newest backup, or the error naming that backup."""
    try:
        return lookup.find(number)
    except lookup.NotInBackupError as missing:
        raise _missing(missing) from None


def _missing(missing: lookup.NotInBackupError) -> cli_shell.CliError:
    """The error for a number the backup lacks, naming the newest backup's date."""
    if missing.taken is None:
        why = f"there is no backlog backup in {lookup.backup_dir()} yet"
    else:
        why = f"the newest backlog backup is from {missing.taken}"
    return cli_shell.no_such_issue(
        f"#{missing.number} is not in the backlog backup",
        why=why,
        next_step=f"dev-org show {missing.number} reads it from GitHub",
    )
