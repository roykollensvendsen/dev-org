"""Every requirement of a project's specification belongs to an epic (issue #4373).

A small made-up specification names three requirements; the epics on a
stand-in board name two of them, and the check lists the third.
"""

from __future__ import annotations

from dev_org.core.adapter_contracts.board import BoardAdapter
from dev_org.core.requirement_epics import (
    epic_bodies,
    requirement_ids,
    uncovered,
    uncovered_requirements,
)

SPEC = """# ABC specification

ABC-R1: the app starts.
ABC-R2: the app saves a note.
ABC-R3: the app shares a note. See also ABC-R1.
"""


class _Board:
    """A board behind the board contract, holding issues as listed rows."""

    def __init__(
        self, rows: list[dict[str, object]], full: dict[str, dict[str, object]] | None = None
    ) -> None:
        self.rows = rows
        self.full = full or {}
        self.read: list[str] = []
        self.written: list[str] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return self.rows

    def read_issue(self, external_id: str) -> dict[str, object]:
        self.read.append(external_id)
        return self.full[external_id]

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.written.append(f"{external_id} {fields}")


def _epic(number: str, body: str) -> dict[str, object]:
    return {"external_id": number, "labels": ["type:epic"], "body": body}


def test_the_check_lists_the_requirement_no_epic_names() -> None:
    board = _Board(
        [
            _epic("1", "Covers ABC-R1 and ABC-R3."),
            {"external_id": "2", "labels": ["type:slice"], "body": "Part of epic #1\n\nABC-R2"},
            _epic("3", "ABC-R10 is another project's id"),
        ]
    )
    assert isinstance(board, BoardAdapter)
    assert uncovered_requirements(SPEC, board) == ["ABC-R2"]
    assert board.written == []


def test_every_requirement_covered_leaves_nothing() -> None:
    board = _Board([_epic("1", "ABC-R1, ABC-R2"), _epic("2", "- ABC-R3")])
    assert uncovered_requirements(SPEC, board) == []


def test_ids_are_found_once_in_order() -> None:
    assert requirement_ids(SPEC) == ["ABC-R1", "ABC-R2", "ABC-R3"]
    assert requirement_ids("xABC-R1 ABC-R12x") == []


def test_a_longer_id_does_not_cover_a_shorter_one() -> None:
    assert uncovered(["ABC-R1"], ["ABC-R10"]) == ["ABC-R1"]


def test_a_listing_without_labels_reads_the_issue_through_the_contract() -> None:
    board = _Board(
        [{"external_id": "7", "body": "ABC-R1"}],
        full={"7": _epic("7", "ABC-R1")},
    )
    assert epic_bodies(board) == ["ABC-R1"]
    assert board.read == ["7"]
