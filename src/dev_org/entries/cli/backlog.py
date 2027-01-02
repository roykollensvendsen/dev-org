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

``dev-org backlog differences`` names each task found on only one side, and
each field that differs on a task held by both. It exits 0 when nothing
differs and 1 otherwise, so step 3 of the own-backlog plan can wait on it;
``--json`` prints one ``dev-org.backlog-drift.v1`` document (issue #4476).

``dev-org backlog edit <number>`` changes a task's title, text, priority or
labels on the board and in the store in one step, keeping who did it
(issue #4667).

``dev-org backlog import FILE`` (or ``--file FILE``) reads an export file
into an empty store (issue #4744); ``dev-org backlog export FILE`` writes
every stored task and its history to that file, the same bytes each time
while the backlog does not change (issue #4688).
"""

from __future__ import annotations

import getpass
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.board.store.task_diff import task_diff
from dev_org.core.board.store.task_diff_days import agreed_since_from_trace
from dev_org.entries.cli import cli_shell, durable_store
from dev_org.foundation.archive.backlog import export as backlog_export
from dev_org.foundation.archive.backlog import lookup
from dev_org.foundation.archive.backlog.drift import drift
from dev_org.foundation.archive.backlog.edit import Edit, EditRefusedError, Stamp, edit_task
from dev_org.foundation.archive.backlog.fill import stored_issue
from dev_org.foundation.support import hub_repo
from dev_org.service.hosts import board_wiring, hub_store
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from dev_org.foundation.archive.backlog.edit import IssueBoard
    from dev_org.foundation.state.models import BacklogTask
    from dev_org.foundation.state.store import BacklogStore
    from dev_org.model.board.board import BoardIssue

    #: Finds the entry for a number, or raises the command's error for it.
    Finder = Callable[[int], tuple[dict[str, Any], lookup.Backup]]

#: The tracker a stored task's issue number is looked up under.
TRACKER = "github"

#: What a store that cannot be read, or holds a broken task, raises.
UNREADABLE_STORE: tuple[type[Exception], ...] = (*hub_store.UNREACHABLE, ValueError)
#: The priorities ``backlog edit --priority`` takes, the store's own levels (BOARD-R36).
PRIORITIES = ("P0", "P1", "P2")


def backlog(args: argparse.Namespace) -> int:
    """Look up an old issue or pull request, or compare the stored tasks with the board.

    ``dev-org backlog show <number>`` prints the entry and says whether it is
    an issue or a pull request; ``--json`` prints it as one document, as the
    backup stores it. Nothing is asked of GitHub. A number the newest backup
    does not hold exits 1 and names that backup's date.

    ``dev-org backlog diff`` names each open issue whose stored task differs,
    and the fields that do; a board or a store it cannot read exits 3.

    ``dev-org backlog differences`` also names a stored open task GitHub no
    longer holds open, and exits 1 while any task differs.

    ``dev-org backlog edit <number>`` changes the task on the board and in
    the store; a number the store lacks or an inbox issue exits 1.
    """
    action = getattr(args, "action", None)
    if action == "diff":
        return _diff(as_json=bool(getattr(args, "json", False)))
    if action == "differences":
        return _differences(as_json=bool(getattr(args, "json", False)))
    if action == "edit":
        return _edit(args)
    if action == "import":
        return _import(file_named(args))
    if action == "export":
        return _export(file_named(args))
    return print_entry(args, command="backlog show", find=_find)


def file_named(args: argparse.Namespace) -> str | None:
    """The file ``import`` or ``export`` was given, by ``--file`` or after the action."""
    return getattr(args, "file", None) or getattr(args, "number", None)


def _export(file: str | None) -> int:
    """Write every stored task and its history to the named file (issue #4688)."""
    if not file:
        raise cli_errors.usage("no export file was named", next_step="dev-org backlog export <path>")
    store: BacklogStore | None = durable_store.open_store(read_only=True)
    if store is None:
        raise cli_errors.log_unreadable()
    try:
        document = backlog_export.export(store)
        path = backlog_export.write_document(document, Path(file))
    except UNREADABLE_STORE as error:
        raise cli_shell.unreachable(
            "the stored tasks cannot be read or written out", why=str(error)[:200], next_step="dev-org doctor"
        ) from None
    tasks, changes = len(document["tasks"]), len(document["changes"])
    cli_shell.result(f"exported {tasks} tasks and {changes} changes to {path}")
    return int(cli_shell.Exit.OK)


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


def _differences(*, as_json: bool) -> int:
    """Print each task found on one side only or differing in a field; exit 1 while one does (issue #4476)."""
    try:
        issues = [issue for issue in map(stored_issue, _open_issues()) if issue is not None]
        found = _stored_read(lambda store: drift(issues, store))
    except cli_shell.CliError as error:
        if as_json:
            return cli_shell.json_error(error)
        raise
    printed = [json.dumps(found.document(), ensure_ascii=False)] if as_json else found.lines()
    for line in printed:
        cli_shell.result(line)
    return int(cli_shell.Exit.FAILED if found.differs else cli_shell.Exit.OK)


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
    return _stored_read(lambda store: store.all_backlog_tasks())


def _stored_read[T](read: Callable[[BacklogStore], T]) -> T:
    """What ``read`` finds in dev-org's own store, or the error for a store that cannot be read."""
    store: BacklogStore | None = durable_store.open_store(read_only=True)
    if store is None:
        raise cli_errors.log_unreadable()
    try:
        return read(store)
    except UNREADABLE_STORE as error:
        raise cli_shell.unreachable(
            "the stored tasks cannot be read", why=str(error)[:200], next_step="dev-org doctor"
        ) from None


def _edit(args: argparse.Namespace) -> int:
    """Make the typed edit on the board and in the store, or say why it was refused (issue #4667)."""
    wanted = _edit_from(args)
    board = _board()
    store = durable_store.open_store()
    if store is None:
        raise cli_errors.log_unreadable()
    stamp = Stamp(by=str(getattr(args, "by", None) or getpass.getuser()), at=datetime.now(UTC))
    try:
        change = edit_task(store, board, wanted, stamp, in_inbox=_in_inbox(_open_issues(), wanted.number))
    except EditRefusedError as refused:
        number = refused.number
        raise cli_errors.wrong_state(
            f"#{number} was not edited", why=refused.reason, next_step=f"dev-org show {number}"
        ) from None
    if change is None:
        cli_shell.result(f"#{wanted.number} already reads so; nothing was changed")
    else:
        fields = ", ".join(sorted(change.changed))
        cli_shell.result(f"#{wanted.number} edited by {change.changed_by}: {fields}")
    return int(cli_shell.Exit.OK)


def _import(file: str | None) -> int:
    """Read the export file into the empty store, or say in three lines why nothing changed (issue #4744).

    A file that cannot be read or has an unknown schema is refused before the
    store is opened; a store that already holds tasks is refused by the import.
    """
    if not file:
        raise cli_errors.usage("no export file was named", next_step="dev-org backlog import <path>")
    path = Path(file)
    try:
        document = backlog_export.read_export(path)
        backlog_export.check_document(document)
    except backlog_export.UnreadableExportError as error:
        raise _not_imported(path, str(error)) from None
    store = durable_store.open_store()
    if store is None:
        raise cli_errors.log_unreadable()
    try:
        imported = backlog_export.import_backlog(document, store)
    except backlog_export.NotEmptyError as error:
        raise _not_imported(path, str(error), next_step="import into a fresh dev-org") from None
    cli_shell.result(f"imported {len(imported)} tasks from {path}")
    return int(cli_shell.Exit.OK)


def _not_imported(path: Path, why: str, *, next_step: str | None = None) -> cli_shell.CliError:
    """The exit-1 answer for an import that changed nothing."""
    return cli_errors.wrong_state(
        f"{path} was not imported; nothing was changed", why=why, next_step=next_step
    )


def _edit_from(args: argparse.Namespace) -> Edit:
    """The edit the typed options ask for, or the usage error for a wrong one."""
    number = cli_shell.issue_arg(getattr(args, "number", None), command="backlog edit")
    priority = getattr(args, "priority", None)
    if priority is not None and priority not in PRIORITIES:
        raise cli_errors.usage(f'"{priority}" is not a priority', why="a priority is P0, P1 or P2")
    return Edit(
        number,
        title=getattr(args, "title", None),
        text=_body(getattr(args, "body_file", None)),
        priority=priority,
        add_labels=tuple(getattr(args, "add_label", None) or ()),
        remove_labels=tuple(getattr(args, "remove_label", None) or ()),
    )


def _body(path: str | None) -> str | None:
    """The new text read from ``--body-file``, or None when none was named."""
    if path is None:
        return None
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise cli_errors.usage(f"{path} cannot be read", why=str(error)) from None


def _board() -> IssueBoard:
    """The hub's board, as the reading commands open it, or the error for none."""
    board = board_wiring.show_board(hub_repo.hub_repository())
    if board is None:
        raise cli_errors.unreachable("the board cannot be written", why="no GitHub App is set up here")
    return board


def _in_inbox(issues: list[BoardIssue], number: int) -> bool:
    """Whether the open issue with this number still waits for the owner's acceptance."""
    return any(issue.in_inbox for issue in issues if issue.external_id.removeprefix("GH-") == str(number))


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
