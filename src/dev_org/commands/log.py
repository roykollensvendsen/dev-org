"""The ``log`` command: the log page, one event per line, at any width.

The page itself is built by :mod:`dev_org.core.log_view` from the records
of the one store (LOG-R10 to LOG-R15): two opening lines, then the day
lines and one event per line, oldest first. This module is the command's
own argument handling and the few facts the page needs from the world:
where the store is, the terminal's width, the moment of reading, and
whether colour and the UTF-8 marks are allowed (CLI-R14, CLI-R15).
"""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import cli_shell, service
from dev_org.core import log_view
from dev_org.core.log import LogError, LogRecord

if TYPE_CHECKING:
    import argparse
    from collections.abc import Sequence

#: The project a view of an empty log names: the repository this program
#: delivers on, as every command that takes one defaults to it.
_PROJECT_DEFAULT = "roykollensvendsen/dev-org"


def log(args: argparse.Namespace) -> int:
    """Show the log: every event as one line of four columns, oldest first.

    The view opens with the two lines every view opens with: the count of
    what needs the operator, with the first alarm that holds in front, and
    the project, the time of reading and the zone. The whole log is shown;
    filters, folding and following are the next slice of the log page.
    The narrow form (40 columns) is chosen when the terminal is narrower
    than 80 columns, or with --narrow.
    """
    store = service.log_store()
    try:
        records = store.read_all()
    except LogError:
        # The page of an unreadable log is the error itself (LOG-R8); the
        # why: and the kept events' time arrive with the failure slice.
        raise cli_shell.unreachable("the log cannot be read") from None
    narrow = bool(getattr(args, "narrow", False)) or _width() < log_view.STANDARD_WIDTH
    color = sys.stdout.isatty() and "NO_COLOR" not in os.environ
    for line in log_view.render(
        records,
        project=_project(records),
        read_at=datetime.now(UTC).astimezone(),
        narrow=narrow,
        color=color,
        utf8=_names_utf8(),
    ):
        cli_shell.result(line)
    return int(cli_shell.Exit.OK)


def _width() -> int:
    """The form's width: the terminal's, else COLUMNS, else 80, never more."""
    try:
        columns = os.get_terminal_size(sys.stdout.fileno()).columns
    except OSError:
        columns = _columns_env()
    return min(max(columns, 1), log_view.STANDARD_WIDTH)


def _columns_env() -> int:
    """COLUMNS as a number, or the standard width when it is not one."""
    raw = os.environ.get("COLUMNS", "")
    try:
        return int(raw)
    except ValueError:
        return log_view.STANDARD_WIDTH


def _project(records: Sequence[LogRecord]) -> str:
    """The project the view shows: the newest record that names one."""
    for record in reversed(records):
        if record.project:
            return str(record.project)
    return _PROJECT_DEFAULT


def _names_utf8() -> bool:
    """Whether the locale names UTF-8: LC_ALL, else LC_CTYPE, else LANG."""
    for name in ("LC_ALL", "LC_CTYPE", "LANG"):
        value = os.environ.get(name, "")
        if value:
            lowered = value.lower()
            return "utf-8" in lowered or "utf8" in lowered
    return False
