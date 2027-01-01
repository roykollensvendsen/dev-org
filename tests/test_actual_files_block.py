"""Dev-org keeps the changed files in a block of its own on the issue (BOARD-R47)."""

from __future__ import annotations

import pytest

from dev_org.core.delivery.checks.actual_files_record import record
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.board_files import lane_files
from dev_org.model.slices.slice_parser import (
    ACTUAL_FILES_END,
    ACTUAL_FILES_START,
    parse_issue,
    parse_slice,
    read_actual_files,
)

BODY = """Part of epic #198

## Why

Because.

## Acceptance criteria

- [ ] 1. The cart shows its total.
- [x] 2. The total has two decimals.

## Expected files

- src/a.py

## Depends on

- #12 the cart itself
"""

#: A block whose text would change every part of the issue, were it read.
LOUD_BLOCK = f"""{ACTUAL_FILES_START}
## Actual files

- src/z.py

## Acceptance criteria

- [ ] 1. Not a criterion.

## Expected files

- src/not-expected.py

## Depends on

- #99
{ACTUAL_FILES_END}
"""


@pytest.mark.parametrize("before", ["## Why\n", "- [x] 2.", "## Depends on\n", "- #12", None])
def test_the_parser_reads_nothing_inside_the_block(before: str | None) -> None:
    at = len(BODY) if before is None else BODY.index(before)
    body = BODY[:at] + LOUD_BLOCK + BODY[at:]
    assert parse_issue(body) == parse_issue(BODY)
    assert parse_slice(body) == parse_slice(BODY)
    assert parse_issue(body.replace("\n", "\r\n")) == parse_issue(BODY)


class _Board:
    """A gateway double that keeps one issue body, as the delivery writes it."""

    def __init__(self, body: str) -> None:
        self.body = body

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"number": external_id, "body": self.body}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        del external_id
        self.body = str(fields["body"])


def _written(body: str, *files: str) -> str:
    """The body after a delivery recorded its changed files on the issue."""
    board = _Board(body)
    assert record(board, "5687", files)
    return board.body


def _block(*files: str) -> str:
    names = "".join(f"- {name}\n" for name in files)
    return f"{ACTUAL_FILES_START}\n## Actual files\n\n{names}{ACTUAL_FILES_END}"


@pytest.mark.parametrize("after", ["", "\n", "\n\nA person's note.  \n\n\n## Notes\r\n\r\n- mine\n\n"])
def test_a_second_write_replaces_only_the_marked_block(after: str) -> None:
    first = _written(BODY, "src/old.py", "src/b.py")
    assert first == f"{BODY}\n{_block('src/b.py', 'src/old.py')}\n"
    second = _written(first.removesuffix("\n") + after, "src/new.py")
    assert second == f"{BODY}\n{_block('src/new.py')}{after}"
    assert read_actual_files(second) == {"src/new.py"}


@pytest.mark.parametrize("after", ["", "\n", "\n\n## Split into\n\n- #7 A part\n"])
def test_an_old_section_is_read_and_then_replaced_by_the_block(after: str) -> None:
    body = f"{BODY}\n## Actual files\n\n- src/[id].tsx\n- src/old.py{after}"
    issue = BoardIssue(external_id="1", title="1", body=body, has_open_pr=True)
    assert lane_files(issue) == {"src/[id].tsx", "src/old.py"}
    assert _written(body, "src/new.py") == f"{BODY}\n{_block('src/new.py')}{after}"


@pytest.mark.parametrize(
    "text",
    [
        "I measured these by hand.",
        "- the parser, and its tests",
        "- src/b.py\n- src/a.py",
        "- src/a.py\n\nThese are the ones I touched.",
    ],
)
def test_a_section_a_person_wrote_under_the_old_heading_is_kept(text: str) -> None:
    body = f"{BODY}\n## Actual files\n\n{text}\n"
    assert read_actual_files(body) == frozenset()
    written = _written(body, "src/new.py")
    assert written == f"{body}\n{_block('src/new.py')}\n"
    assert read_actual_files(written) == {"src/new.py"}


def test_a_start_marker_without_its_end_hides_nothing() -> None:
    body = BODY.replace("## Expected files", f"{ACTUAL_FILES_START}\n## Expected files")
    assert parse_issue(body) == parse_issue(BODY)
    assert read_actual_files(body) == frozenset()
