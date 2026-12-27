"""Running each suspect alone names the test that made a snapshot-only change (issue #5056).

The reports here are written by the session report's own renderer, so the
script is tested against the format a real session keeps. The first test runs
real pytest processes whose tests write through a shell, the case only the
folder snapshot sees.
"""

from __future__ import annotations

import pathlib
import sys
from typing import TYPE_CHECKING

import live_state_writes
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import replay_suspects

if TYPE_CHECKING:
    from pathlib import Path

OPERATOR = pathlib.Path("/home/op")
LOCK = "/home/op/.local/state/dev-org/loop.lock"

#: Three tests: only ``test_writer`` writes the lock, through a shell child.
_SUSPECT_FILE = """
import os
import subprocess


def test_reader():
    assert os.environ["HOME"]


def test_writer():
    lock = os.path.join(os.environ["XDG_STATE_HOME"], "dev-org", "loop.lock")
    subprocess.run(["sh", "-c", f"mkdir -p $(dirname {lock}) && echo held > {lock}"], check=True)


def test_idle():
    pass
"""


def _report(path: str, suspects: tuple[str, ...]) -> str:
    """A session report with one snapshot-only change at ``path`` and these suspects."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(live_state_writes, "_RECORDS", [])
        live_state_writes.record_outside("created", path, None, suspects=suspects)
        return live_state_writes.render()


def _writes_for(guilty: set[str]) -> replay_suspects.Runner:
    """A runner whose tests in ``guilty`` write the lock inside the home they are given."""

    def run(test: str, env: dict[str, str]) -> None:
        if test in guilty:
            lock = pathlib.Path(env["HOME"]) / ".local/state/dev-org/loop.lock"
            lock.parent.mkdir(parents=True, exist_ok=True)
            lock.write_text("held")

    return run


def test_names_the_single_suspect_whose_lone_run_writes(tmp_path: Path) -> None:
    """Of three suspects run alone in real pytest processes, only the writer is named."""
    suspects = tmp_path / "suspects" / "test_suspects.py"
    suspects.parent.mkdir()
    suspects.write_text(_SUSPECT_FILE)
    tests = tuple(f"{suspects}::{name}" for name in ("test_reader", "test_writer", "test_idle"))

    lines = replay_suspects.replay(_report(LOCK, tests), tmp_path / "homes", OPERATOR)

    assert lines == [f"{LOCK}: written by {tests[1]}"]


@pytest.mark.parametrize(
    ("guilty", "said"),
    [(set(), "no suspect changed it when run alone"), ({"a", "c"}, "2 suspects changed it when run alone")],
)
def test_says_so_in_one_line_and_names_no_test_when_none_or_several_write(
    tmp_path: Path, guilty: set[str], said: str
) -> None:
    """When none or more than one suspect writes, the one line names no test."""
    lines = replay_suspects.replay(_report(LOCK, ("a", "b", "c")), tmp_path, OPERATOR, _writes_for(guilty))

    assert lines == [f"{LOCK}: {said}; no test named"]


def test_refuses_to_start_in_the_operators_own_home() -> None:
    """Given the operator's own home, or a folder above it, no test is run at all."""
    ran: list[str] = []
    own = next(iter(replay_suspects.operator_homes()))

    for home in (own, own.parent):
        with pytest.raises(replay_suspects.OperatorHomeError):
            replay_suspects.replay(_report(LOCK, ("a",)), home, OPERATOR, lambda test, _env: ran.append(test))

    assert ran == []


def test_main_refuses_the_operators_home_with_a_failing_exit(tmp_path: Path) -> None:
    """The command line ends with a failing exit and a reason when given the operator's home."""
    report = tmp_path / "report.txt"
    report.write_text(_report(LOCK, ("a",)))
    own = pathlib.Path.home()

    assert replay_suspects.main(["--report", str(report), "--home", str(own)]) == 2
