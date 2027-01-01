"""A delivered issue carries the files its branch really changed (issue #544)."""

from __future__ import annotations

import logging
import pathlib
from typing import TYPE_CHECKING

from dev_org.core.delivery.checks import actual_files_record
from dev_org.model.board import board, board_files
from dev_org.model.board.board import BoardIssue, select
from dev_org.model.board.board_files import expected_files, lane_files, overlap_partners
from dev_org.model.names.labels import READY_LABEL
from dev_org.model.results import actual_files
from dev_org.model.slices.slice_parser import (
    ACTUAL_FILES_END,
    ACTUAL_FILES_HEADING,
    ACTUAL_FILES_START,
    read_actual_files,
)

if TYPE_CHECKING:
    import pytest

BODY = """## Why

Because.

## Expected files

- src/a.py

## Depends on

- nothing
"""


class _Board:
    """A gateway double that keeps one issue body in memory."""

    def __init__(self, body: str, *, fail: bool = False) -> None:
        self.body = body
        self.fail = fail
        self.writes = 0

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"number": external_id, "body": self.body}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        del external_id
        if self.fail:
            msg = "GitHub refused the write"
            raise RuntimeError(msg)
        self.writes += 1
        self.body = str(fields["body"])


def test_the_changed_files_are_written_and_expected_files_stay_as_written() -> None:
    board = _Board(BODY)
    assert actual_files_record.record(board, "544", ["src/b.py", "src/a.py"])
    assert read_actual_files(board.body) == {"src/a.py", "src/b.py"}
    assert "## Expected files\n\n- src/a.py\n" in board.body
    assert board.body.startswith(BODY.rstrip("\n"))


def test_an_older_actual_files_section_is_replaced_not_repeated() -> None:
    board = _Board(BODY)
    actual_files_record.record(board, "544", ["src/old.py"])
    actual_files_record.record(board, "544", ["src/new.py"])
    assert board.body.count(ACTUAL_FILES_HEADING) == 1
    assert read_actual_files(board.body) == {"src/new.py"}


def test_a_section_in_the_middle_is_replaced_in_place() -> None:
    body = "## Actual files\n\n- src/old.py\n\n## Expected files\n\n- src/a.py\n"
    updated = actual_files.with_actual_files(body, ["src/c.py"])
    block = f"{ACTUAL_FILES_START}\n## Actual files\n\n- src/c.py\n{ACTUAL_FILES_END}\n"
    assert updated == f"{block}\n## Expected files\n\n- src/a.py\n"


def test_a_failed_write_is_logged_and_never_ends_the_delivery(caplog: pytest.LogCaptureFixture) -> None:
    board = _Board(BODY, fail=True)
    with caplog.at_level(logging.ERROR, logger="dev_org.core.delivery.checks.actual_files_record"):
        assert not actual_files_record.record(board, "544", ["src/a.py"])
    assert "544" in caplog.text
    assert board.body == BODY


def test_a_gateway_that_cannot_rewrite_an_issue_is_skipped() -> None:
    assert not actual_files_record.record(object(), "544", ["src/a.py"])


def test_the_writer_leans_only_on_the_issue_grammar() -> None:
    source = pathlib.Path(actual_files.__file__).read_text(encoding="utf-8")  # issues #4890 and #5309
    imports = [line for line in source.splitlines() if line.startswith("from dev_org")]
    assert imports == ["from dev_org.model.slices import slice_parser"]


def test_the_delivery_records_the_files_right_after_its_pull_request_opens() -> None:
    source = pathlib.Path("src/dev_org/core/delivery/steps/delivery/attempt.py").read_text(
        encoding="utf-8"
    )  # issue #2326
    opened = source.index("pr_number, body = open_reviewed_pr(")  # opens after its review (issue #1453)
    recorded = source.index("record_actual_files(self.gateway, external_id, self._changed_paths(branch))")
    assert opened < recorded < source.index('self._step = "opened"', opened)


def _issue(number: str, expected: str, actual: str | None, *, open_pr: bool) -> BoardIssue:
    body = BODY.replace("src/a.py", expected)
    if actual is not None:
        body = actual_files.with_actual_files(body, [actual])
    return BoardIssue(
        external_id=number, title=number, body=body, has_open_pr=open_pr, labels=frozenset({READY_LABEL})
    )


def test_the_file_rules_take_the_actual_files_as_data_not_by_reading_them() -> None:
    """Neither the board nor its file rules import the writer module (issue #5309)."""
    for module in (board, board_files):
        source = pathlib.Path(module.__file__ or "").read_text(encoding="utf-8")
        assert "dev_org.model.results.actual_files" not in source, module.__name__
    body = actual_files.with_actual_files(BODY, ["src/b.py"])
    issue = BoardIssue(external_id="1", title="1", body=body, has_open_pr=True)
    assert issue.actual_files == {"src/b.py"}
    assert lane_files(issue) == {"src/b.py"}


def test_lane_files_use_the_actual_files_only_while_the_pull_request_is_open() -> None:
    assert lane_files(_issue("1", "src/a.py", "src/b.py", open_pr=True)) == {"src/b.py"}
    assert lane_files(_issue("1", "src/a.py", "src/b.py", open_pr=False)) == {"src/a.py"}
    assert lane_files(_issue("1", "src/a.py", None, open_pr=True)) == {"src/a.py"}


def test_issues_whose_actual_files_overlap_are_not_run_at_once() -> None:
    in_flight = _issue("1", "src/a.py", "src/shared.py", open_pr=True)
    waiting = _issue("2", "src/shared.py", None, open_pr=False)
    assert expected_differs(in_flight, waiting)
    assert overlap_partners(waiting, [in_flight]) == ["1"]
    skipped: list[str] = []
    chosen = select(
        [waiting],
        running_files=[lane_files(in_flight)],
        on_skip=lambda issue, _reason: skipped.append(issue.external_id),
    )
    assert skipped == ["2"]
    assert chosen is None


def expected_differs(one: BoardIssue, other: BoardIssue) -> bool:
    """Whether two issues' expected-files guesses share nothing."""
    return not (expected_files(one.body) & expected_files(other.body))
