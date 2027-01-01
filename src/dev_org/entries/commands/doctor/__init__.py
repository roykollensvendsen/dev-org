"""The ``doctor`` command: is everything this program needs in place? (CLI-R24).

``doctor`` makes the checks DEL-R32 names, one row each, and prints the
report of them with the two generation lines of GEN-R38 after it. The
checks live in ``checks`` and return plain rows; ``report`` renders them.
The exit code is 1 when a delivery needs what is missing, or when the
current generation is missing or broken (GEN-R38). A source that is down
is a finding here, so ``doctor`` never exits 3.

The seams a test replaces (the rows, the version, the loop, the clock and
the notes) are read from this package when the command runs.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_shell
from dev_org.entries.commands import lessons as _lessons
from dev_org.entries.commands.doctor import checks as _checks
from dev_org.entries.commands.doctor import report
from dev_org.entries.commands.doctor.backup_note import backup_note
from dev_org.entries.commands.doctor.checks import (
    CHECK_NAMES,
    NOT_REQUIRED,
    REPO,
    Row,
    _check_leftovers,
    _check_log,
    _check_scratch_disk,
    _kept_note,
    _leftover_process_note,
    _loop_running,
    _rows,
    _version,
)
from dev_org.entries.commands.doctor.credit_note import credit_note
from dev_org.entries.commands.doctor.loop_copy import loop_copy_row
from dev_org.entries.commands.doctor.report import generation_report

if TYPE_CHECKING:
    import argparse


def _now() -> datetime:
    """The moment the hub is checked, in local time."""
    return datetime.now().astimezone()


def doctor(args: argparse.Namespace) -> int:
    """The hub's health: one row per check DEL-R32 names (CLI-R24).

    ``dev-org doctor`` makes the checks DEL-E2 shows, one row each: name,
    state and what was found, in the page's order, with the notes and
    then what is missing. The exit code is 1 when a delivery needs what
    is missing; a source that is down is a finding, never exit 3. It
    changes nothing.
    """
    del args
    now = _now()
    rows = _rows()
    required_missing = [row for row in rows if row.state == "MISSING" and row.name not in NOT_REQUIRED]
    # The disk warning (t-GH-823), what dev-org keeps aside (t-GH-873) and
    # engine processes left in an ended delivery (t-GH-879) and a stale or
    # unrestorable backup (issue #4284) are notes an operator should see,
    # never a missing delivery prerequisite.
    found = (
        _check_scratch_disk(),
        _kept_note(),
        _leftover_process_note(),
        backup_note(),
        credit_note(),  # an engine whose provider account is empty (issue #5262)
        loop_copy_row(),  # a loop run from a development checkout fails (DEL-R35, issue #6167)
        _lessons.doctor_note(REPO, _checks._run),
    )
    lines = report.render(rows, [row for row in found if row is not None], now)
    gen_lines, gen_code = generation_report()
    lines.append("")
    lines.extend(gen_lines)
    if not _loop_running():
        lines.extend(["", "start the loop with:", "  dev-org start"])
    for line in lines:
        cli_shell.result(line)
    if required_missing or gen_code:
        return int(cli_shell.Exit.FAILED)
    return int(cli_shell.Exit.OK)


__all__ = [
    "CHECK_NAMES",
    "REPO",
    "Row",
    "_check_leftovers",
    "_check_log",
    "_version",
    "doctor",
    "generation_report",
]
