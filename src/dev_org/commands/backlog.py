"""The ``backlog`` command: dev-org's own copy of old issues, and the drift report.

``dev-org backlog show <number>`` prints one entry from the newest backlog
backup in the state folder, saying whether it is an issue or a pull request
and which day's backup it came from. It reads the disk only and makes no call
to GitHub, so it answers while GitHub is down. ``--json`` prints the entry as
one document, in the shape the backup stores it.

``dev-org backlog differences`` compares the stored tasks (own-backlog.md,
step 2) with the open issues read from GitHub and prints every difference:
each task found on only one side, and each field that differs on a task held
by both. It exits 0 when there is no difference and 1 otherwise; ``--json``
prints one ``dev-org.backlog-drift.v1`` document.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from dev_org import cli_shell, hub_repo
from dev_org.backlog import lookup
from dev_org.commands import durable_store
from dev_org.commands import status as _status
from dev_org.core import backlog_drift

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from dev_org.core.board import BoardIssue
    from dev_org.state.models import BacklogTask
    from dev_org.state.store import BacklogStore

    #: Finds the entry for a number, or raises the command's error for it.
    Finder = Callable[[int], tuple[dict[str, Any], lookup.Backup]]


def backlog(args: argparse.Namespace) -> int:
    """Look up an old issue or pull request, or report where store and GitHub differ.

    ``dev-org backlog show <number>`` prints the entry and says whether it is
    an issue or a pull request; ``--json`` prints it as one document, as the
    backup stores it. ``dev-org backlog differences`` prints where the stored
    tasks and GitHub differ, exiting 0 when there is none and 1 otherwise.
    """
    if getattr(args, "action", "show") == "differences":
        return differences(args)
    return print_entry(args, command="backlog show", find=_find)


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


def differences(args: argparse.Namespace) -> int:
    """Print where the stored tasks and GitHub differ; exit 1 when they differ.

    ``dev-org backlog differences`` reads the store's whole tasks and the open
    issues from GitHub, and reports each task on only one side and each field
    that differs on a task both sides hold. ``--json`` prints one
    ``dev-org.backlog-drift.v1`` document. A task the store keeps as history is
    not reported as missing: it is done, so the open read has no reason to
    carry it. Exit 0 means the two agree.
    """
    report = _report()
    if getattr(args, "json", False):
        cli_shell.json_result(_document(report))
    else:
        for line in _lines(report):
            cli_shell.result(line)
    return int(cli_shell.Exit.OK) if not report.has_differences() else int(cli_shell.Exit.FAILED)


# -- the report ---------------------------------------------------------------


def _report() -> backlog_drift.DriftReport:
    """The drift between the stored tasks and the open GitHub issues."""
    repo = hub_repo.hub_repository()
    stored = _stored_tasks(_store())
    github = _github_tasks(_board(repo))
    return backlog_drift.compare(stored, github)


def _store() -> BacklogStore | None:
    """The durable log, read-only; None when it cannot be reached."""
    try:
        return durable_store.open_store(read_only=True)
    except Exception:  # noqa: BLE001 - any failure here is one answer: the log is down
        return None


def _board(repo: str) -> list[BoardIssue]:
    """Every open issue of ``repo``, as the selector sees it."""
    return _status._board(repo)


def _stored_tasks(store: BacklogStore | None) -> list[backlog_drift.ComparableTask]:
    """The store's tasks as comparable views, each keyed by its GitHub number."""
    if store is None:
        return []
    views: list[backlog_drift.ComparableTask] = []
    for task in store.all_backlog_tasks():
        number = _github_number(task)
        if number is not None:
            views.append(
                backlog_drift.ComparableTask(
                    number=number,
                    title=task.title,
                    status=task.status,
                    labels=tuple(sorted(task.labels)),
                    text=task.text,
                )
            )
    return views


def _github_number(task: BacklogTask) -> int | None:
    """The GitHub number a stored task carries, or None when it carries none."""
    return task.tracker_numbers.get("github")


def _github_tasks(issues: list[BoardIssue]) -> list[backlog_drift.ComparableTask]:
    """The open issues as comparable views, each keyed by its number."""
    return [
        backlog_drift.ComparableTask(
            number=int(issue.external_id),
            title=issue.title,
            status="open",
            labels=tuple(sorted(issue.labels)),
            text=issue.body,
        )
        for issue in issues
        if issue.external_id.isdigit()
    ]


def _document(report: backlog_drift.DriftReport) -> dict[str, object]:
    """The report as one ``dev-org.backlog-drift.v1`` document."""
    return {
        "schema": backlog_drift.FORMAT,
        "only_stored": list(report.only_stored),
        "only_github": list(report.only_github),
        "differing": {
            str(number): list(fields) for number, fields in report.differing.items()
        },
    }


def _lines(report: backlog_drift.DriftReport) -> list[str]:
    """The report as text: each side's missing tasks, then each differing field."""
    if not report.has_differences():
        return ["dev-org backlog differences: the stored tasks and GitHub agree."]
    lines: list[str] = []
    if report.only_stored:
        lines.append("only in the store: " + ", ".join(f"#{n}" for n in report.only_stored))
    if report.only_github:
        lines.append("only on GitHub: " + ", ".join(f"#{n}" for n in report.only_github))
    for number, fields in report.differing.items():
        names = ", ".join(fields)
        lines.append(f"#{number}: {names} differ")
    return lines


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
