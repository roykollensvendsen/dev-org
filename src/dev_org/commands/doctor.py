"""The ``doctor`` command: the setup question, answered.

DEL-R32 names the checks; this slice answers the generations part of it.

This slice builds the two generation lines of GEN-R38: the first names the
generation that is current and what it was built from, the second names each
installed generation with ``(current)``, ``(fallback)`` or its record's
verdict, or says ``none: this program runs from a development checkout``.
Doctor exits with code 1 when ``current`` is missing or broken, or its record
exists and is not ``baseline`` or ``qualified``; generation 1, before it
writes its own record (GEN-R39), counts as in place.

The other checks of DEL-R32 — the fourteen rows of DEL-E2 — belong to their
own slices; until they land, this command answers the generation question
alone. A source that is down is a finding here, so doctor never exits 3
(CLI-R24).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import cli_shell
from dev_org.core import record
from dev_org.core.tmux_sessions import TmuxSessions
from dev_org.state import generations

if TYPE_CHECKING:
    import argparse
    from pathlib import Path

#: The label field the two generation lines share, as GEN-E9 sets it.
_LABEL_WIDTH = 13

#: The verdicts a current record may hold and still count as in place (GEN-R38).
_IN_PLACE_VERDICTS = ("baseline", "qualified")


def doctor(args: argparse.Namespace) -> int:  # noqa: ARG001 - the CLI shape
    """Print the two generation lines, the tmux answer, and exit per GEN-R38."""
    lines, code = generation_report()
    for line in lines:
        cli_shell.result(line)
    tmux_rows = tmux_report()
    for line in tmux_rows:
        cli_shell.result(line)
    return code


def tmux_report() -> list[str]:
    """The ``tmux`` row: why the loop runs without tmux, when it does (TMUX-R25).

    A missing or too-old tmux, or an operator's own ``devorg`` session the loop
    must leave alone, is a finding named on its own row — the same one
    ``dev-org attach`` reports. When tmux is in order, or there is nothing to
    say, no row is printed, so the doctor's other answers stay unchanged.
    """
    probe = TmuxSessions().probe()
    if not probe.present or not probe.version_ok:
        return [_line("tmux", probe.missing_reason)]
    if probe.operators:
        return [_line("tmux", "a session named devorg exists that dev-org did not make; the loop runs without tmux")]
    return []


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
        record = state.records.get(state.current)
        if record is not None and record.get("verdict") not in _IN_PLACE_VERDICTS:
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
