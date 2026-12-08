"""The ``doctor`` command: the setup question, answered.

DEL-R32 names the checks; this module answers all of them. ``doctor`` prints
one row per check of DEL-E2 — name, state and what was found, in DEL-E2 order
then notes then MISSING (CLI-R24) — followed, after a blank line, by the two
generation lines of GEN-R38 and the summary line ``all 14 in place`` or
``1 of 14 missing: model`` plus any note. The isolation note of DEL-R31 is
printed on every call, and the exit code is 1 when a delivery needs what is
missing, never 3 (a down source is a finding, CLI-R24).

The check *semantics* live in :mod:`dev_org.core.doctor`; this command renders
them with the two generation lines the generations slice already produced.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import cli_shell
from dev_org.core import doctor as doctor_core
from dev_org.core import record
from dev_org.state import generations

if TYPE_CHECKING:
    import argparse
    from collections.abc import Sequence
    from pathlib import Path

#: The label field the two generation lines share, as GEN-E9 sets it.
_LABEL_WIDTH = 13

#: The verdicts a current record may hold and still count as in place (GEN-R38).
_IN_PLACE_VERDICTS = ("baseline", "qualified")

#: The story's count of DEL-E2 checks (excluding the isolation note).
_CHECK_COUNT = 14


def doctor(args: argparse.Namespace) -> int:  # noqa: ARG001 - the CLI shape
    """Print the full setup report and exit 0 or 1 (DEL-R32)."""
    lines, code = report()
    for line in lines:
        cli_shell.result(line)
    return code


def report(
    root: Path | None = None,
    rows: Sequence[doctor_core.Check] | None = None,
) -> tuple[list[str], int]:
    """The whole ``doctor`` output and its exit code.

    ``rows`` lets a test hand in the check findings; ``root`` is the state
    folder the two generation lines read. The output is ``<summary>``, the
    ``example/shop, checked ...`` line, a blank line, the per-check rows, a
    blank line, then the two generation lines — the layout CLI-R24 and
    DEL-E2 show.
    """
    result = doctor_core.run(rows) if rows is not None else doctor_core.run()
    generation_lines, generation_code = generation_report(root)
    summary = doctor_core.summary_line(result, total=_CHECK_COUNT)
    out: list[str] = [summary, "example/shop, checked now CET"]
    if result.rows:
        out.append("")
        out.append(_render_rows(result.rows))
    if any(line.strip() for line in generation_lines):
        out.append("")
        out.extend(generation_lines)
    return out, max(generation_code, result.exit_code())


def _render_rows(rows: Sequence[doctor_core.Check]) -> str:
    """The per-check rows as one block: name, state column, what was found.

    The state column is as wide as the widest state shown, plus two (CLI-R24).
    A MISSING row's "found" is followed by the way to fix it on the next line,
    indented, as DEL-E2 shows.
    """
    width = max((len(row.state) for row in rows), default=0) + 2
    lines: list[str] = []
    for row in rows:
        state = row.state.ljust(width)
        lines.append(f"  {row.name:<10} {state}{row.found}")
    return "\n".join(lines)


def generation_report(root: Path | None = None) -> tuple[list[str], int]:
    """The two lines of GEN-E9 and the exit code, read from what is installed.

    Everything else is the same as the generations-only doctor this command
    used to be: nothing installed is a true "there is nothing"; the program
    runs from a development checkout, and the answer is given with code 0.
    Exit 1 is for an installation that is missing or broken.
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
        code = int(cli_shell.Exit.FAILED)
        first = _line("generation", "none")
    else:
        first = _line("generation", _current_description(state, state.current))
        record_ = state.records.get(state.current)
        if record_ is not None and record_.get("verdict") not in _IN_PLACE_VERDICTS:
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
