"""The mend issue of a red main is a slice the loop can pick (issue #4412)."""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from dev_org.core.merge.main_watch.main_watch import MainRun
from dev_org.model.slices.slice_parser import parse_issue
from dev_org.service.loop.loop_wiring.main_mend import main_mend

if TYPE_CHECKING:
    from collections.abc import Sequence

DOCS = "tests/test_documented_commands.py"
DURATIONS = "src/dev_org/core/delivery/steps/delivery/tests/test_durations_cover_the_suite.py"
FAILING = (
    f"{DOCS}::test_a_documented_command_prints_what_the_page_says[dev-org modules --help]",
    f"{DURATIONS}::test_every_test_file_has_a_duration",
    f"{DOCS}::test_a_documented_command_prints_what_the_page_says[dev-org work --help]",
)
T0 = dt.datetime(2026, 12, 25, 19, 14, tzinfo=dt.UTC)


class Board:
    """A board stand-in that keeps the one issue the mend files."""

    def __init__(self) -> None:
        self.filed: list[tuple[str, str, tuple[str, ...]]] = []

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        self.filed.append((title, body, tuple(labels)))
        return "4411"

    def list_open_prs(self) -> list[dict[str, object]]:
        return []

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        del label
        return []


def _filed_mend(tests: Sequence[str]) -> tuple[str, str, tuple[str, ...]]:
    """The issue the running loop's mend files for a main red for an hour on ``tests``."""
    board = Board()
    mend = main_mend(board)
    mend.now = lambda: T0 + dt.timedelta(hours=1)
    red = [MainRun("r" * 40, T0, green=False, run_id="7", failing_tests=tuple(tests))]
    mend.look(red, lambda _name, _fields: None)
    assert len(board.filed) == 1
    return board.filed[0]


def test_the_filed_mend_issue_reads_with_no_fault_by_the_slice_grammar() -> None:
    title, body, labels = _filed_mend(FAILING)
    parsed = parse_issue(body, title=title, labels=labels)
    assert parsed.faults == ()


def test_the_mend_issue_lists_the_file_of_each_failing_test_once() -> None:
    title, body, labels = _filed_mend(FAILING)
    assert parse_issue(body, title=title, labels=labels).expected_files == (DOCS, DURATIONS)


def test_a_mend_with_no_failing_test_file_still_lists_where_to_start() -> None:
    title, body, labels = _filed_mend(("checks",))
    parsed = parse_issue(body, title=title, labels=labels)
    assert parsed.faults == ()
    assert parsed.expected_files == ("tests/",)
