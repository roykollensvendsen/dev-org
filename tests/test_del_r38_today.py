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


def test_today_names_the_child_process_gap_in_plain_words() -> None:
    """A child that is not Python is caught only by the snapshot, which names suspects (issue #4855)."""
    today = _del_r38_today()
    assert "`git` or a shell script, is caught only by the folder snapshot" in today
    assert "names the worker and every test then running on any worker" in today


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


def test_today_says_the_snapshot_fails_the_running_test_not_the_maker() -> None:
    """The snapshot blames the test that was running, not the one that wrote (issue #4913)."""
    today = _del_r38_today()
    assert "A test's Python child process carries the same hook" in today
    assert "is named only through the test that was running" not in today


_COMMANDS_STATE = (
    "a change only the folder snapshot saw is listed with the commands the suspect tests started"
)


def test_today_lists_the_commands_the_suspects_started() -> None:
    """A snapshot-only change names the commands its suspects ran, and the gap left (issue #5016)."""
    today = _del_r38_today()
    assert _COMMANDS_STATE in today.lower()
    assert "with the program it ran (issue #4990)" in today
    assert "names who could have written" in today


def test_today_names_how_a_writer_is_found() -> None:
    """The snapshot names one writer by time, by `git` path or by test name (issue #5171)."""
    today = _del_r38_today()
    assert "The snapshot names one writer" in today
    for issue in ("(issue #5061)", "(issue #5090)", "#5128)"):
        assert issue in today, issue
    assert "Otherwise the list is still only a suspect list" in today


def test_today_names_the_logged_shell_run_as_a_writer() -> None:
    """A logged shell run in or above the path names one writer (issues #5193, #5203, #5285, #5444)."""
    today = _del_r38_today()
    assert "when a logged shell run worked in or above it (issue #5193)" in today
    assert "so a shell wrapper ahead of it on `PATH` can fill the shell run log (issue #5203)" in today
    assert "such a wrapper stands ahead of `sh` and `bash`" in today


def test_today_names_the_leak_count_as_the_sandbox_measure() -> None:
    """The leak count decides when the mount sandbox is due, and the gap stays plain (issue #5285)."""
    today = _del_r38_today()
    assert "`scripts/leak_count.py` (issue #4987)" in today
    assert "its verdict `sandbox: due` says the mount sandbox above is due" in today
    assert "Otherwise the list is still only a suspect list" in today
    assert (Path(__file__).resolve().parents[1] / "scripts" / "leak_count.py").is_file()


def test_today_drops_never_who_did() -> None:
    """The old claim that the list never names the writer is gone (issue #5171)."""
    assert "never who did" not in _del_r38_today()


def test_status_gives_del_r38_the_same_state() -> None:
    """The status page's fault for DEL-R38 says the same as the rule (issue #5016)."""
    status = _SPEC.with_name("status.md").read_text(encoding="utf-8")
    fault = " ".join(status.split("**Fault 5.**", 1)[1].split("- **Fault 6.**", 1)[0].split())
    assert "(DEL-R38)" in fault
    assert _COMMANDS_STATE in fault


def test_folder_snapshot_failure_names_the_test_and_the_path() -> None:
    """The folder snapshot's failure names the test and the path it changed (issue #4964)."""
    test = "tests/test_x.py::test_writes"
    path = "/home/op/.local/state/dev-org/leak.txt"
    text = _live_folders_guard.message(test, [f"created {path}"], ())
    assert test in text
    assert path in text
