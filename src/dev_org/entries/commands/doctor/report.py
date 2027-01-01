"""The report of ``doctor``: the checks' rows in the page's columns (CLI-R24).

The state is ``ok``, ``note`` or ``MISSING``, in a column as wide as the
widest state shown plus two. Rows come in the order of DEL-E2, then the
notes, then what is missing with the way to fix it. The first line is
``all 14 in place`` or ``1 of 14 missing: model``, then ``, 1 note`` when
there are notes. The two generation lines of GEN-R38 are read from what is
installed side by side under the state folder (GEN-R32). Nothing here runs
a check; it renders the rows it is given.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_shell, cli_view
from dev_org.entries.commands.doctor.checks import CHECK_NAMES, ISOLATION_NOTE, REPO, Row
from dev_org.foundation.state import generations
from dev_org.foundation.state.generation_record import check as record

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path

#: The state column: two spaces past the widest state shown (CLI-R24).
STATE_PAD = 2

#: The name column's width: the widest check name plus its pad.
NAME_WIDTH = 12


def render(rows: list[Row], notes: list[Row], now: datetime) -> list[str]:
    """The heading and every row: the checks, then the notes, then what is missing.

    ``notes`` are the extra note rows found beside the DEL-E2 checks (the
    disk, what is kept aside, processes left behind); the isolation note
    is always drawn before them (DEL-R31).
    """
    missing = [row for row in rows if row.state == "MISSING"]
    ordered = [row for row in rows if row.state != "MISSING"]
    ordered.append(Row(*ISOLATION_NOTE))
    ordered.extend(notes)
    ordered.extend(missing)
    state_width = max(len(row.state) for row in ordered) + STATE_PAD
    zone = cli_view.zone_name(now)
    lines = [
        _heading(rows, notes),
        f"{REPO}, checked {cli_view.clock(now)} {zone}".rstrip(),
        "",
    ]
    for row in ordered:
        lines.extend(_row_lines(row, cli_view.view_width(), state_width))
    return lines


def _row_lines(row: Row, width: int, state_width: int) -> list[str]:
    """One row: its name and state in the page's columns, its text under them."""
    prefix = f"  {row.name:<{NAME_WIDTH}}{row.state:<{state_width}}"
    indent = len(prefix)
    room = max(width - indent, 1)
    lines: list[str] = []
    for chunk in row.found.split("\n"):
        wrapped = cli_view.wrap(chunk, room) if chunk else [""]
        if not lines:
            lines.append(prefix + wrapped[0])
        else:
            lines.append(" " * indent + wrapped[0])
        lines.extend(" " * indent + line for line in wrapped[1:])
    if row.fix:
        lines.extend(" " * indent + line for line in cli_view.wrap(row.fix, room))
    if row.command:
        lines.append(f"  {row.command}")
    return lines


def _heading(rows: list[Row], notes: list[Row]) -> str:
    """Line 1 with its counts: only a note counts as one; a FAIL is named on its own (issue #6167)."""
    note_count = len([row for row in [*rows, *notes] if row.state == "note"]) + 1
    failing = len([row for row in notes if row.state == "FAIL"])
    first = _first_line(rows, note_count)
    return f"{first}, {failing} failing" if failing else first


def _first_line(rows: list[Row], note_count: int) -> str:
    """Line 1: all in place, or what is missing and by how many."""
    missing = [row for row in rows if row.state == "MISSING"]
    if not missing:
        first = f"all {len(CHECK_NAMES)} in place"
    else:
        names = ", ".join(row.name for row in missing)
        first = f"{len(missing)} of {len(CHECK_NAMES)} missing: {names}"
    if note_count:
        first += f", {note_count} note{'s' if note_count != 1 else ''}"
    return first


# --------------------------------------------------------------------------
# The generation lines: what is installed side by side, and which is current
# (the rules GEN-R32, GEN-R38 and GEN-E9 set)
# --------------------------------------------------------------------------

#: The label field the two generation lines share, as GEN-E9 sets it.
_LABEL_WIDTH = 13

#: The verdicts a current record may hold and still count as in place (GEN-R38).
_IN_PLACE_VERDICTS = ("baseline", "qualified")


def generation_report(root: Path | None = None) -> tuple[list[str], int]:
    """The two lines of GEN-E9 and the exit code, read from what is installed.

    Nothing installed is a true "there is nothing": the program runs from a
    development checkout, and that is where dev-org runs today (GEN-R32), so
    the answer is given and the code stays 0. Exit 1 is for an installation
    that is missing or broken: ``current`` absent while generations are
    installed, ``current`` pointing at nothing, or a current record whose
    verdict is not ``baseline`` or ``qualified``.
    """
    state = generations.inspect(root)
    nothing_installed = not state.installed and state.current is None and not state.current_broken
    if nothing_installed:
        return (
            [
                _line("generation", "none"),
                _line("installed", "none: this program runs from a development checkout"),
            ],
            int(cli_shell.Exit.OK),
        )

    code = int(cli_shell.Exit.OK)
    if state.current is None or state.current_broken:
        # An installation exists but names no current generation: missing or broken.
        code = int(cli_shell.Exit.FAILED)
        first = _line("generation", "none")
    else:
        first = _line("generation", _current_description(state, state.current))
        gen_record = state.records.get(state.current)
        if gen_record is not None and gen_record.get("verdict") not in _IN_PLACE_VERDICTS:
            code = int(cli_shell.Exit.FAILED)

    return [first, _line("installed", _installed_list(state))], code


def _current_description(state: generations.InstallState, current: int) -> str:
    """What the current generation is: its number, its program, and what it was built from."""
    twin = state.records.get(current)
    version = generations.program_version()
    if twin is not None:
        program = record.as_dict(twin.get("program"))
        if program.get("version"):
            version = str(program["version"])
        built_from = record.as_dict(twin.get("built_from"))
        if built_from.get("specification"):
            commit = str(built_from.get("commit") or "")[:7]
            source = f"specification {built_from['specification']}"
            if commit:
                source = f"{source} at {commit}"
            return f"{current} (program {version}), from {source}"
    return f"{current} (program {version}), from no frozen specification"


def _installed_list(state: generations.InstallState) -> str:
    """Each installed generation with its mark: (current), (fallback) or its record's verdict."""
    current_record = state.records.get(state.current) if state.current is not None else None
    parent = current_record.get("written_by_generation") if current_record else None
    marks = []
    for number in state.installed:
        if state.current == number and not state.current_broken:
            mark = "current"
        elif parent == number:
            mark = "fallback"
        elif number in state.records:
            mark = str(state.records[number].get("verdict"))
        else:
            mark = "no record"
        marks.append(f"{number} ({mark})")
    return ", ".join(marks)


def _line(label: str, value: str) -> str:
    """One of the two lines: the label in its field, the value after it (GEN-E9)."""
    return (label.ljust(_LABEL_WIDTH) + value).rstrip()
