"""The suite never writes the live loop's stop marker or trace (night deaths of 10-11 Dec).

Every delivery runs this suite on the machine where ``dev-org work --loop``
runs. Two ``dev-org stop`` tests wrote the operator's real
``~/.local/state/dev-org/loop-stop``; the live loop read it at its next
boundary, let its lanes finish and exited cleanly (``EXIT=0``) with no line
saying why. The ``work`` tests also appended fake ``t-GH-1``/``t-GH-2``
events to the real ``follow.jsonl``. These tests pin the guard in
``conftest.py`` that gives each test its own folders and refuses the rest.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

import conftest
import pytest

from dev_org import cli, service
from dev_org.state import forms

if TYPE_CHECKING:
    import pathlib


def _is_operator_path(path: pathlib.Path) -> bool:
    return conftest.in_operator_folder(path)


def test_every_test_gets_its_own_stop_marker_trace_and_state_folder() -> None:
    """The marker, the trace folder and the state folder are the test's own, never the operator's."""
    assert not _is_operator_path(service.STOP_MARKER)
    assert not _is_operator_path(service.CONFIG_DIR / "follow.jsonl")
    assert not _is_operator_path(forms.loop_stop_path())
    assert not _is_operator_path(forms.state_dir())


def test_dev_org_stop_writes_the_marker_into_the_tests_own_folder(
    the_operators_loop_is_left_alone: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org stop`` run by a test lands in the test's folder; the live loop never sees it."""
    assert cli.main(["stop"]) == 0
    capsys.readouterr()
    assert service.STOP_MARKER.exists()
    assert service.STOP_MARKER.is_relative_to(the_operators_loop_is_left_alone)
    assert conftest.OPERATOR_WRITES == []


def test_a_write_into_an_operator_folder_is_refused_and_recorded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The audit hook blocks the write and records it, even when the caller swallows OSError.

    A stand-in folder plays the operator's here, so the proof never touches
    the real one.
    """
    stand_in = tmp_path / "operator-state"
    stand_in.mkdir()
    monkeypatch.setattr(conftest, "OPERATOR_FOLDERS", (os.path.realpath(stand_in),))
    marker = stand_in / "loop-stop"

    with pytest.raises(PermissionError):
        marker.write_text("", encoding="utf-8")
    assert not marker.exists()
    assert [f"open {marker}"] == conftest.OPERATOR_WRITES

    # The service writes its marker best-effort (OSError suppressed); the
    # write is still blocked and still recorded, so the fixture fails the test.
    conftest.OPERATOR_WRITES.clear()
    monkeypatch.setattr(service, "STOP_MARKER", marker)
    service.write_loop_stop_request()
    assert not marker.exists()
    assert conftest.OPERATOR_WRITES, "a swallowed write must still be recorded"
    conftest.OPERATOR_WRITES.clear()  # this test expected it; do not fail on teardown


def test_a_path_in_the_suites_own_working_dir_is_never_an_operator_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A delivery worktree's own files stay its own, though under the state folder.

    The suite verifies itself inside a delivery worktree, which lives at
    ``~/.local/state/dev-org/work/...`` — under the operator's state folder the
    guard protects. The live loop's marker, lock and trace sit at the state
    folder's root; a path that stays inside the suite's own working directory
    (its files, its attempt sandbox, a ``shutil.rmtree`` of one of its scratch
    folders, whose audit names are bare fd-relative entries) can never reach
    them, so it is no operator folder.
    """
    parent = str(Path.cwd().resolve().parent)
    monkeypatch.setattr(conftest, "OPERATOR_FOLDERS", (parent,))
    # A bare name stays inside the working directory: not an operator folder.
    assert not conftest.in_operator_folder("leftover.txt")
    # A path that climbs out of the working directory into the protected
    # folder above still is one, so the live folder stays protected.
    assert conftest.in_operator_folder(Path("..") / "loop-stop")


def test_a_delivery_scratch_inside_the_state_folder_is_the_suites_own(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The delivery's scratch is the suite's temporary folder, so writing there is allowed.

    A delivery runs its checks with the temporary folder in its own scratch
    under the operator's state folder (t-GH-823). On 15 December the guard
    refused that folder and every delivery's check failed at start. The rest
    of the state folder, such as the loop's stop marker, still refuses.
    """
    state = tmp_path / "operator-state"
    scratch = state / "work" / "scratch" / "attempt-checks"
    scratch.mkdir(parents=True)
    monkeypatch.setattr(conftest, "OPERATOR_FOLDERS", (os.path.realpath(state),))
    monkeypatch.setattr(conftest, "_SUITE_TMP", os.path.realpath(scratch))

    assert not conftest.in_operator_folder(scratch / "pytest-of-roy" / "a.txt")
    assert conftest.in_operator_folder(state / "loop-stop")
