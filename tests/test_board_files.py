"""The board's file rules, tested where they now live (issue #2143)."""

from __future__ import annotations

from dev_org.core import board, board_files
from dev_org.core.board import BoardIssue

BODY = "## Expected files\n\n- src/dev_org/core/board.py\n- tests/\n\n## Depends on\n\n- nothing\n"


def _issue(number: str, body: str, *, has_branch: bool = False) -> BoardIssue:
    return BoardIssue(external_id=number, title=f"issue {number}", body=body, has_branch=has_branch)


def test_a_folder_entry_overlaps_a_file_inside_it() -> None:
    """A directory entry ending in ``/`` holds every file below it."""
    assert board_files.files_overlap(["tests/"], ["tests/test_board.py"])
    assert board_files.files_overlap(["tests/test_board.py"], ["tests/"])


def test_two_different_files_do_not_overlap() -> None:
    """Two distinct paths, even in the same folder, share nothing."""
    assert not board_files.files_overlap(["src/a.py"], ["src/b.py"])
    assert not board_files.files_overlap(["tests"], ["tests/test_board.py"])


def test_an_issue_with_no_expected_files_overlaps_nothing() -> None:
    """No declared list is "nothing", never "every file"."""
    bare = _issue("1", "No list here.")
    holder = _issue("2", BODY, has_branch=True)
    assert board_files.expected_files(bare.body) == frozenset()
    assert not board_files.has_expected_files(bare.body)
    assert board_files.overlap_partners(bare, [holder]) == []
    assert not board_files.files_overlap(board_files.expected_files(bare.body), ["tests/"])


def test_expected_files_reads_the_list_up_to_the_next_heading() -> None:
    """The bullets under ``## Expected files`` are the names, and stop at ``##``."""
    assert board_files.expected_files(BODY) == {"src/dev_org/core/board.py", "tests/"}


def test_only_a_peer_holding_a_claim_is_an_overlap_partner() -> None:
    """A waiting peer blocks nothing; one with a branch does."""
    mine = _issue("1", BODY)
    waiting = _issue("2", BODY)
    holding = _issue("3", BODY, has_branch=True)
    assert board_files.overlap_partners(mine, [mine, waiting, holding]) == ["3"]


def test_the_board_still_offers_the_moved_names() -> None:
    """Callers that import from the board get the same functions."""
    for name in ("expected_files", "has_expected_files", "lane_files", "declared_files"):
        assert getattr(board, name) is getattr(board_files, name)
    assert board.files_overlap is board_files.files_overlap
    assert board.overlap_partners is board_files.overlap_partners
