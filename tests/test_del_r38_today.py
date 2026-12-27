"""DEL-R38's status line tells what the suite's guards do today (issue #4839).

BOX-R5 asks every surface to tell the same story. The specification once
named a log leak that was gone (issue #617) and none of the guards that
exist now; these tests keep the "Today" sentence in step with the guards.
"""

from __future__ import annotations

from pathlib import Path

import _live_folders_guard
import live_state_writes

_SPEC = Path(__file__).resolve().parents[1] / "spec" / "delivery.md"


def _del_r38_today() -> str:
    """The "Today" part of DEL-R38, joined onto one line."""
    text = _SPEC.read_text(encoding="utf-8")
    block = text.split("**DEL-R38**", 1)[1].split("\n\n", 1)[0]
    return " ".join(block.split("Today:", 1)[1].split())


def test_today_names_the_guards_and_not_the_closed_leak() -> None:
    today = _del_r38_today()
    for guard in (
        "write audit hook",
        "report",
        "snapshot of the operator's log",
        "tmux guard",
        "GitHub guard",
    ):
        assert guard in today, guard
    assert "#617" not in today


def test_today_says_what_the_guards_cannot_see() -> None:
    today = _del_r38_today()
    assert "No leak is known." in today
    assert "cannot see a write made by a child process" in today
    assert "slips past the hook in a subprocess" in (live_state_writes.__doc__ or "")


def test_today_names_the_folder_snapshot_and_drops_nothing_sees() -> None:
    """The folder snapshot of issue #4830 is named, and the old 'nothing sees' is gone (issue #4855)."""
    today = _del_r38_today()
    assert "folder snapshot before and after each test" in today
    assert "(#4830, #4838)" in today
    assert "nothing yet sees" not in today


def test_today_says_the_snapshot_names_the_tests_then_running() -> None:
    """A child that is not Python is caught by the snapshot, which names the tests then running (#4905)."""
    today = _del_r38_today()
    assert "`git` or a shell script, is caught only by the folder snapshot" in today
    assert "names the worker and every test then running on any worker" in today
    assert "The snapshot does not name the test that made the write" not in today


def test_today_says_a_python_child_is_refused_and_named_by_its_test() -> None:
    """The guard in every Python child is named with what built it (issue #4906)."""
    today = _del_r38_today()
    assert "No hook yet watches a Python child process" not in today
    assert "refuses the write before the file is made, names the test" in today
    assert "(issue #4866, commit `487aa9087`)" in today
    assert "recorded by the inner test's name (issue #4866, commit `c78feb546`)" in today


def test_today_states_the_remaining_gap_as_the_child_that_is_not_python() -> None:
    """Only a child that is not Python is left to the snapshot (issue #4906)."""
    today = _del_r38_today()
    assert "a child that is not Python, such as `git` or a shell script" in today
    assert "a Python one or one that is not Python" not in today
    assert "No slice yet closes this gap" in today


def test_today_says_a_gone_child_is_named_through_the_running_test() -> None:
    """A child gone before the snapshot is named only through the running test (issues #4913, #4914)."""
    today = _del_r38_today()
    assert "A test's Python child process carries the same hook" in today
    assert "has exited before the snapshot is named only through the test that was running" in today
    assert "names as suspects the tests whose child processes were alive" in today


def test_folder_snapshot_failure_names_the_test_and_the_path() -> None:
    """The folder snapshot's failure names the test and the path it changed (issue #4964)."""
    test = "tests/test_x.py::test_writes"
    path = "/home/op/.local/state/dev-org/leak.txt"
    text = _live_folders_guard.message(test, [f"created {path}"], ())
    assert test in text
    assert path in text
