"""DEL-R38's status line tells what the suite's guards do today (issue #4839).

BOX-R5 asks every surface to tell the same story. The specification once
named a log leak that was gone (issue #617) and none of the guards that
exist now; these tests keep the "Today" sentence in step with the guards.
"""

from __future__ import annotations

from pathlib import Path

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
    """A child that is not Python is caught only by the snapshot, which names no test (issue #4855)."""
    today = _del_r38_today()
    assert "`git` or a shell script, is caught only by the snapshot" in today
    assert "The snapshot does not name the test that made the write" in today
