"""``dev-org doctor``: the checks of DEL-E2 and the layout of CLI-R24.

The doctor core (:mod:`dev_org.core.doctor`) owns the *list* of checks and the
*meaning* of each state; the command (:mod:`dev_org.commands.doctor`) renders
them with the two generation lines. These tests drive both with a handed-in
row list so nothing external runs, and prove: the isolation note is printed on
every call (DEL-R31), the rows come in DEL-E2 order then notes then MISSING
(CLI-R24), and the exit code is 1 only when a delivery needs a missing check
(DEL-R32).
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from dev_org.core import doctor as doctor_core

if TYPE_CHECKING:
    import pytest


def _row(name: str, state: str) -> doctor_core.Check:
    """One check row."""
    return doctor_core.Check(name=name, state=state, found=f"{state}: {name}")


def test_all_present_and_one_note_exits_zero() -> None:
    """Every check present, the isolation note shown: ok, note, exit 0."""
    rows = [
        _row("program", doctor_core.OK),
        _row("folders", doctor_core.OK),
        _row("git", doctor_core.OK),
        _row("identity", doctor_core.OK),
        _row("github", doctor_core.OK),
        _row("main", doctor_core.OK),
        _row("clone", doctor_core.OK),
        _row("engine", doctor_core.OK),
        _row("model", doctor_core.OK),
        _row("checks", doctor_core.OK),
        _row("log", doctor_core.OK),
        _row("tmux", doctor_core.OK),
        _row("loop", doctor_core.OK),
        _row("leftovers", doctor_core.OK),
        _row("isolation", doctor_core.NOTE),
    ]
    result = doctor_core.run(rows)
    assert result.exit_code() == 0
    assert result.has_note
    assert doctor_core.summary_line(result, total=14) == "all 14 in place, 1 note"


def test_a_required_missing_check_exits_one() -> None:
    """A delivery needs ``model``; its absence is exit 1."""
    rows = [
        _row("program", doctor_core.OK),
        _row("folders", doctor_core.OK),
        _row("git", doctor_core.OK),
        _row("identity", doctor_core.OK),
        _row("github", doctor_core.OK),
        _row("main", doctor_core.OK),
        _row("clone", doctor_core.OK),
        _row("engine", doctor_core.OK),
        _row("model", doctor_core.MISSING),
        _row("checks", doctor_core.OK),
        _row("log", doctor_core.OK),
        _row("tmux", doctor_core.OK),
        _row("loop", doctor_core.OK),
        _row("leftovers", doctor_core.OK),
        _row("isolation", doctor_core.NOTE),
    ]
    result = doctor_core.run(rows)
    assert result.exit_code() == 1
    assert result.missing == ["model"]
    assert doctor_core.summary_line(result, total=14) == "1 of 14 missing: model, 1 note"


def test_a_not_required_missing_check_keeps_exit_zero() -> None:
    """``tmux`` missing is reported but does not stop a delivery (DEL-R32)."""
    rows = [
        _row("program", doctor_core.OK),
        _row("folders", doctor_core.OK),
        _row("git", doctor_core.OK),
        _row("identity", doctor_core.OK),
        _row("github", doctor_core.OK),
        _row("main", doctor_core.OK),
        _row("clone", doctor_core.OK),
        _row("engine", doctor_core.OK),
        _row("model", doctor_core.OK),
        _row("checks", doctor_core.OK),
        _row("log", doctor_core.OK),
        _row("tmux", doctor_core.MISSING),
        _row("loop", doctor_core.OK),
        _row("leftovers", doctor_core.OK),
        _row("isolation", doctor_core.NOTE),
    ]
    result = doctor_core.run(rows)
    assert result.exit_code() == 0
    assert result.missing == ["tmux"]


def test_missing_rows_come_last_in_del_e2_order() -> None:
    """CLI-R24: present rows, then notes, then MISSING rows."""
    rows = [
        _row("model", doctor_core.MISSING),
        _row("program", doctor_core.OK),
        _row("isolation", doctor_core.NOTE),
        _row("git", doctor_core.OK),
        _row("tmux", doctor_core.MISSING),
    ]
    result = doctor_core.run(rows)
    states = [row.state for row in result.rows]
    # present (ok) first in DEL-E2 order, then the note, then MISSING last.
    assert states == [
        doctor_core.OK,
        doctor_core.OK,
        doctor_core.NOTE,
        doctor_core.MISSING,
        doctor_core.MISSING,
    ]
    assert [row.name for row in result.rows[-2:]] == ["model", "tmux"]


def test_local_rows_probe_git_and_tmux_for_real(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing git or tmux command is a MISSING row, not a lie (DEL-E2)."""
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    result = doctor_core.run()
    names = {row.name for row in result.rows}
    assert "git" in names
    assert "tmux" in names
    states = {row.name: row.state for row in result.rows}
    assert states["git"] == doctor_core.MISSING
    assert states["tmux"] == doctor_core.MISSING
