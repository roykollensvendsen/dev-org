"""The older title of a red-main issue, "Mend red main: <test>", taken as the watch's own (issue #6759).

Red-main issues were once filed as "Mend red main: <test>", and the fix-forward
mend still files that title. The watch looked only for "Main is red:", so on
02.01 three such issues stayed open and ready while main was green, and a new
"Main is red" issue was filed for a test one of them already named. This module
says which titles name the same test, and closes an old-titled issue whose test
passed in a green run, with a comment naming the run.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from dev_org.core.merge.main_watch.main_watch import TITLE_MARK

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.model.results.main_runs import MainRun

#: The title mark of a mend issue, and of the red-main issues filed before the watch's own mark.
MEND_MARK = "Mend red main"


class OpenTitled(Protocol):
    """What closing the old titles needs from the board host: the open issues of one title mark."""

    def open_issues_titled(self, mark: str) -> Sequence[tuple[str, str]]:
        """The open issues whose title starts with ``mark``, as ``(number, title)``."""
        ...


def twin_title(title: str) -> str | None:
    """The "Mend red main" title for the same test as a "Main is red" title; None for any other title."""
    head = f"{TITLE_MARK}:"
    if not title.startswith(head):
        return None
    return f"{MEND_MARK}:{title[len(head) :]}"


def named_test(title: str) -> str:
    """The test a "Mend red main: <test>" title names, or "" when the title names none."""
    head = f"{MEND_MARK}:"
    return title[len(head) :].strip() if title.startswith(head) else ""


def passed_in(test: str, green: MainRun) -> bool:
    """Whether the named test passed in the run: the run is green and does not name it failing."""
    return bool(test) and green.green and test not in green.failing_tests


def old_green_note(test: str, green: MainRun) -> str:
    """The comment that closes an old-titled red-main issue once its test passed."""
    run = f"run {green.run_id}" if green.run_id else "the run"
    return (
        f"Main is green: `{test}` passed in {run} at {green.sha[:12]} "
        f"({green.finished:%H:%M} UTC). The watch closes this older red-main issue."
    )


def close_old(board: OpenTitled, green: MainRun, close: Callable[[str, str], None]) -> list[str]:
    """Close each open "Mend red main" issue whose test passed in the green run; return their numbers."""
    closed: list[str] = []
    for number, title in board.open_issues_titled(f"{MEND_MARK}:"):
        test = named_test(title)
        if passed_in(test, green):
            close(number, old_green_note(test, green))
            closed.append(number)
    return closed
