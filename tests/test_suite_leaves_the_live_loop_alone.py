"""The suite never reads or writes the operator's live folders (10-11 Dec reads, DEL-R62).

Every delivery runs this suite on the machine where ``dev-org work --loop``
runs. Two ``dev-org stop`` tests wrote the operator's real
``~/.local/state/dev-org/loop-stop``; the live loop read it at its next
boundary, let its lanes finish and exited cleanly (``EXIT=0``) with no line
saying why. The ``work`` tests also appended fake ``t-GH-1``/``t-GH-2``
events to the real ``follow.jsonl``. On the night of 13 to 14 December two
more tests read the operator's own settings, so the local checks failed for
every delivery while GitHub's passed. These tests pin the guard in
``conftest.py`` that gives each test its own folders and refuses or records
the rest (DEL-R62).
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

import conftest
import live_state_writes
import pytest
from _nested_run import plain_env

from dev_org import cli
from dev_org.foundation.state import forms
from dev_org.service.loop import loop_control, service

if TYPE_CHECKING:
    import pathlib


def _the_checkout_lies_elsewhere(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """Keep a stand-in folder out of the suite's checkout, where a delivery's TMPDIR lies (issue #3437)."""
    monkeypatch.setattr(conftest, "_SUITE_DIR", os.path.realpath(tmp_path / "checkout"))


def _is_operator_path(path: pathlib.Path) -> bool:
    return conftest.in_operator_folder(path)


def test_every_test_gets_its_own_stop_marker_trace_and_state_folder() -> None:
    """The marker, the trace folder and the state folder are the test's own, never the operator's."""
    assert not _is_operator_path(loop_control.STOP_MARKER)
    assert not _is_operator_path(service.CONFIG_DIR / "follow.jsonl")
    assert not _is_operator_path(forms.loop_stop_path())
    assert not _is_operator_path(forms.state_dir())


def test_dev_org_stop_writes_the_marker_into_the_tests_own_folder(
    the_operators_loop_is_left_alone: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org stop`` run by a test lands in the test's folder; the live loop never sees it."""
    assert cli.main(["stop"]) == 0
    capsys.readouterr()
    assert loop_control.STOP_MARKER.exists()
    assert loop_control.STOP_MARKER.is_relative_to(the_operators_loop_is_left_alone)
    assert conftest.OPERATOR_WRITES == []


def test_a_write_into_an_operator_folder_is_refused_and_recorded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The audit hook blocks the write and records it, even when the caller swallows OSError.

    A stand-in folder plays the operator's here, so the proof never touches
    the real one.
    """
    _the_checkout_lies_elsewhere(monkeypatch, tmp_path)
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
    monkeypatch.setattr(loop_control, "STOP_MARKER", marker)
    loop_control.write_loop_stop_request()
    assert not marker.exists()
    assert conftest.OPERATOR_WRITES, "a swallowed write must still be recorded"
    conftest.OPERATOR_WRITES.clear()  # this test expected it; do not fail on teardown
    live_state_writes.begin_session()  # this proof's writes are a stand-in, not a leak (DEL-R38)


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
    _the_checkout_lies_elsewhere(monkeypatch, tmp_path)
    state = tmp_path / "operator-state"
    scratch = state / "work" / "scratch" / "attempt-checks"
    scratch.mkdir(parents=True)
    monkeypatch.setattr(conftest, "OPERATOR_FOLDERS", (os.path.realpath(state),))
    monkeypatch.setattr(conftest, "_SUITE_TMP", os.path.realpath(scratch))

    assert not conftest.in_operator_folder(scratch / "pytest-of-roy" / "a.txt")
    assert conftest.in_operator_folder(state / "loop-stop")


def _write_a_settings_file(folder: pathlib.Path) -> pathlib.Path:
    """A settings file in ``folder``, written before the folder is an operator's."""
    folder.mkdir(parents=True, exist_ok=True)
    settings = folder / "config.toml"
    settings.write_text("merge = true\n", encoding="utf-8")
    return settings


def test_a_read_of_an_operator_file_is_recorded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The audit hook records a plain read of the operator's folders (DEL-R62).

    A read cannot be refused on the spot without breaking the code under
    test, so it is recorded and the per-test fixture fails the test at its
    end with the test's and the file's names. The settings file is written
    before the folders move (so the write is not refused), and read after
    they move (so the read is recorded). A stand-in folder plays the
    operator's here, so the proof never touches the real one.
    """
    _the_checkout_lies_elsewhere(monkeypatch, tmp_path)
    settings = _write_a_settings_file(tmp_path / "operator-config")
    monkeypatch.setattr(conftest, "OPERATOR_FOLDERS", (os.path.realpath(settings.parent),))
    assert settings.read_text(encoding="utf-8") == "merge = true\n"
    assert [str(settings)] == conftest.OPERATOR_READS
    conftest.OPERATOR_READS.clear()  # this test expected it; do not fail on teardown


def test_a_read_outside_the_operators_folders_is_not_recorded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A test's own settings file is not the operator's, so reading it is fine."""
    own = _write_a_settings_file(tmp_path / "my-config")
    monkeypatch.setattr(conftest, "OPERATOR_FOLDERS", (os.path.realpath(tmp_path / "operator-config"),))
    own.read_text(encoding="utf-8")
    assert conftest.OPERATOR_READS == []


def test_a_read_of_the_operators_folder_fails_the_suite_by_name(
    tmp_path: pathlib.Path,
) -> None:
    """A child suite whose one test reads an operator file fails on that read.

    The child is written into the test's own temporary folder, never under
    ``tests/``, because a nested check in another worker walks the tree and
    fails on a stray file (t-GH-1122). The project's root conftest is loaded as a
    plugin, with the repository root and the tests folder on the import path. The child points the
    operator folders at a stand-in so it never reads the real ones, and the
    failure must name both the child test and the file it read (DEL-R62).
    """
    reader = [
        "from __future__ import annotations",
        "import pathlib, conftest, pytest",
        "def test_reads_the_operators_settings(monkeypatch, tmp_path):",
        "    stand_in = pathlib.Path('__CONFIG__')",
        "    settings = stand_in / 'config.toml'",
        "    monkeypatch.setattr(conftest, 'OPERATOR_FOLDERS', (str(stand_in),))",
        "    assert settings.read_text(encoding='utf-8') == 'merge = true\\n'",
    ]
    tests = Path(__file__).resolve().parent
    suite = tmp_path / "child-suite"
    suite.mkdir()
    child = suite / f"_operator_read_proof_{uuid.uuid4().hex}_tmp.py"
    settings = _write_a_settings_file(tmp_path / "operator-read-stand-in")
    child.write_text("\n".join(reader).replace("__CONFIG__", str(settings.parent)), encoding="utf-8")
    root = tests.parent  # the project's conftest.py sits here; the shared helpers it imports sit in ``tests``
    path = os.pathsep.join(p for p in (str(root), str(tests), os.environ.get("PYTHONPATH", "")) if p)
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            *("-p", "no:cacheprovider", "-p", "no:randomly", "-p", "conftest"),
            *("--rootdir", str(suite), "--confcutdir", str(suite), str(child)),
        ],
        cwd=suite,
        env={**plain_env(), "PYTHONPATH": path},
        capture_output=True,
        text=True,
        check=False,
    )
    report = done.stdout + done.stderr
    assert done.returncode != 0, report
    assert f"{child.name}::test_reads_the_operators_settings read the operator's" in report, report
    assert "operator-read-stand-in/config.toml" in report, report
