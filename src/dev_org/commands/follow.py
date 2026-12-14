"""The ``follow`` command: the old name of the log page (OD-CLI-2, CLI-R33).

The specification renames the daily commands now, and keeps each old name as an
alias for one generation (OD-CLI-2). ``follow`` is the old name of ``log``:
this module prints the CLI-R33 warning and then runs the ``log`` command, so
``dev-org follow`` shows exactly what ``dev-org log --follow`` shows, one line
per event in the log page's four columns (LOG-R10) — a step gets no line for
its progress (LOG-R16) and repeats fold (LOG-R17).

The old ``--task t-GH-13`` spelling names the issue, ``--since``/``--until``
move the window, ``--watch <n>`` means ``--follow`` with its number ignored,
and ``--cursor`` is accepted, ignored and named in the warning.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org import cli_shell
from dev_org.commands import log as _log
from dev_org.commands.help import old_name_warning

if TYPE_CHECKING:
    import argparse


def follow(args: argparse.Namespace) -> int:
    """Show the log page, as the log command draws it (OD-CLI-2, CLI-R33).

    dev-org follow is the old name of dev-org log for one generation: it
    prints the one warning and then reads the same log store through the same
    page, so the operator sees the work as the log page draws it. --task names
    the issue whose events to show, --since and --until set the window, and
    --watch is the live stream (it means log --follow, its number ignored;
    LOG-R18).
    """
    message = old_name_warning("follow", args)
    if message:
        cli_shell.warning(message)
    issue = _issue_from_task(getattr(args, "task_id", None))
    until = getattr(args, "until", None)
    watch = getattr(args, "watch", None)
    # The old ``--watch`` means ``--follow`` (LOG-R18, CLI-R33); without it the
    # old one-shot ``follow`` was one refresh, so the plain name is a look, not
    # a stream. ``log`` refuses ``--follow`` with ``--until`` (the follow keeps
    # reading after the window ends), so a watch falls back to one look then.
    wants_follow = watch is not None
    args.issue = str(issue) if issue is not None else None
    args.follow = wants_follow and until is None
    return _log.log(args)


def _issue_from_task(task_id: object) -> int | None:
    """The issue number an old ``--task t-GH-13`` names, or None."""
    if not isinstance(task_id, str):
        return None
    match = re.match(r"^t-GH-(\d+)$", task_id.strip())
    return int(match[1]) if match else None
