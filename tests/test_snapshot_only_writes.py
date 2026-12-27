"""The session report counts the changes only the folder snapshot saw (DEL-R38, issue #4922).

A child that is not Python writes past every hook, so only the snapshot the
folder guard takes around each test sees it. These proofs use a throwaway copy
of a live folder, never the operator's real one.
"""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import live_state_writes
import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture(autouse=True)
def _the_proof_does_not_leak_into_the_suite_s_report() -> Iterator[None]:
    """Start and end each proof on empty records, so the suite's report stays clean."""
    live_state_writes.begin_session()
    yield
    live_state_writes.begin_session()


def _shell_writes(target: Path, test: str) -> None:
    """Run a shell child of ``test`` that writes ``target``, as ``git`` or a script would."""
    env = {**os.environ, guard.CHILD_TEST_ENV: test}
    subprocess.run(["/bin/sh", "-c", 'printf stop > "$1"', "sh", str(target)], env=env, check=True)


def test_a_shell_child_write_is_counted_with_its_test_as_suspect(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    """A shell child's write into a copy of a live folder counts as 1, its test a suspect."""
    test = request.node.nodeid
    state = tmp_path / "state"
    state.mkdir()
    (state / "config.toml").write_text("", encoding="utf-8")
    before = guard.snapshot((str(state),))
    _shell_writes(state / "loop-stop", test)
    after = guard.snapshot((str(state),))

    guard.report_changes(test, before, after, (test,), guard.live_child_tests())
    report = live_state_writes.render()

    assert len(live_state_writes.snapshot_only()) == 1
    assert "snapshot only: 1 changes" in report.splitlines()
    entry = f"  - created  {state / 'loop-stop'}  (suspects: "
    listed = [line for line in report.splitlines() if line.startswith(entry)]
    assert len(listed) == 1
    assert test in listed[0]


def test_a_session_with_no_snapshot_only_change_says_zero() -> None:
    """A clean session still carries the count line, saying 0."""
    report = live_state_writes.render()

    assert "snapshot only: 0 changes" in report.splitlines()


def test_a_write_a_hook_recorded_is_not_counted(tmp_path: Path) -> None:
    """A write the audit hook saw is not a snapshot-only change, even when the snapshot saw it too."""
    target = str(tmp_path / "state" / "loop-stop")
    live_state_writes.set_current_test("test_x.py::test_writes")
    live_state_writes.record("open", target)
    live_state_writes.record_outside("created", target, "test_x.py::test_writes")

    assert "snapshot only: 0 changes" in live_state_writes.render().splitlines()


def test_a_change_with_no_test_and_no_suspect_says_so(tmp_path: Path) -> None:
    """A snapshot-only change found outside any test, with no child alive, says no suspect was found."""
    target = str(tmp_path / "state" / "follow.jsonl")
    live_state_writes.record_outside("changed", target, None)

    report = live_state_writes.render()

    assert f"  - changed  {target}  (suspects: no suspect found)" in report.splitlines()
