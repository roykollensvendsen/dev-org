"""A snapshot-only change names the one test whose child could have written it (DEL-R38, issue #5061).

The folder guard knows when each suspect test started a non-Python child and
when that test ended. A change whose time falls inside exactly one of those
lifetimes names that test as its writer; otherwise every suspect stays.
"""

from __future__ import annotations

import subprocess
import time
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import child_process_starts
import live_state_writes

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_FIRST = "suite/test_first.py::test_runs_a_shell"
_SECOND = "suite/test_second.py::test_writes_through_a_shell"

#: How long the two children stand apart, well beyond the guard's slack.
_GAP = 0.3


def _shell_as(test: str, script: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run ``script`` in a shell child started under ``test``'s name, then end that test."""
    monkeypatch.setenv(child_process_starts.CURRENT_TEST_ENV, test)
    # Without the shell run log, so only the child's start and lifetime can name it (issue #5444).
    monkeypatch.delenv("DEVORG_SHELL_SHIM_LOG", raising=False)
    subprocess.run(["sh", "-c", script], check=True)
    child_process_starts.finish(test)


def _judged(test: str, stand_in: Path, before: dict[str, guard.Stamp]) -> tuple[str, str]:
    """Judge the stand-in folder against ``before``: the failure text and the session report."""
    after = guard.snapshot((str(stand_in),))
    live_state_writes.begin_session()
    try:
        _found, text = guard.judge(test, before, after, (test,))
        return text, live_state_writes.render()
    finally:
        live_state_writes.begin_session()


def _fresh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict[str, guard.Stamp]]:
    """A throwaway copy of the folders, no child of another worker, and no earlier start."""
    monkeypatch.setattr(guard, "live_child_tests", tuple)
    child_process_starts.take()
    child_process_starts.take_commands()
    stand_in = tmp_path / "operator-state"
    stand_in.mkdir()
    (stand_in / "settings.toml").write_text("kept\n", encoding="utf-8")
    return stand_in, guard.snapshot((str(stand_in),))


def test_of_two_shell_children_only_the_second_that_wrote_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    stand_in, before = _fresh(tmp_path, monkeypatch)
    _shell_as(_FIRST, "true", monkeypatch)
    time.sleep(_GAP)
    _shell_as(_SECOND, f"echo leak > '{stand_in}/written-by-shell'", monkeypatch)
    text, report = _judged(request.node.nodeid, stand_in, before)
    assert f"; wrote: {_SECOND}; also running: " in text, text
    assert _FIRST in text.split("; wrote: ", 1)[1], text
    line = next(line for line in report.splitlines() if "written-by-shell" in line and "wrote:" in line)
    assert f"(wrote: {_SECOND}; also running: " in line, report
    assert _FIRST in line.split("also running: ", 1)[1], report


def test_a_change_outside_every_child_lifetime_keeps_every_suspect_and_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    stand_in, before = _fresh(tmp_path, monkeypatch)
    _shell_as(_FIRST, "true", monkeypatch)
    time.sleep(_GAP)
    (stand_in / "written-later").write_text("leak\n", encoding="utf-8")
    text, report = _judged(request.node.nodeid, stand_in, before)
    assert "; could not name one writer: its time of change fits no suspect child's lifetime" in text, text
    assert "wrote:" not in text, text
    line = next(line for line in report.splitlines() if "written-later" in line and "suspects:" in line)
    assert request.node.nodeid in line, report
    assert "not narrowed: its time of change fits no suspect child's lifetime" in line, report


def test_a_change_inside_two_child_lifetimes_names_both_and_says_why() -> None:
    lives = [
        child_process_starts.Lifetime(_FIRST, 10.0, 20.0),
        child_process_starts.Lifetime(_SECOND, 15.0, 25.0),
    ]
    writer, why = child_process_starts.writer(17.0, lives, ())
    assert writer == ""
    assert why == f"its time of change fits several suspect children: {_FIRST}, {_SECOND}"


def test_a_live_child_of_unknown_start_keeps_the_change_unnarrowed() -> None:
    lives = [child_process_starts.Lifetime(_FIRST, 10.0, 20.0)]
    assert child_process_starts.writer(15.0, lives, (_SECOND,))[0] == ""
    assert child_process_starts.writer(15.0, lives, ()) == (_FIRST, "")
    assert child_process_starts.writer(None, lives, ())[0] == ""
