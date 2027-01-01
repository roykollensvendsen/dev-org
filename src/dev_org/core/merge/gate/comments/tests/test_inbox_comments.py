"""The outside author is told what the owner decided (issue #4592)."""

from __future__ import annotations

import pytest

from dev_org.core.merge.gate.comments.inbox import answer_author


class SendFailedError(Exception):
    pass


class FakeBoard:
    def __init__(self, *, fail_once: bool = False) -> None:
        self.comments: list[str] = []
        self.closed = False
        self.title = "Outside title"
        self.body = "Outside text"
        self._fail_once = fail_once

    def issue_comments(self, external_id: str) -> list[str]:
        del external_id
        return list(self.comments)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id
        if self._fail_once:
            self._fail_once = False
            raise SendFailedError
        self.comments.append(body)

    def close_issue(self, external_id: str) -> None:
        del external_id
        self.closed = True


def test_an_accepted_issue_gets_one_comment() -> None:
    board = FakeBoard()
    assert answer_author(board, "7", "accepted")
    assert len(board.comments) == 1
    assert "accepted" in board.comments[0]
    assert not board.closed


def test_a_declined_issue_is_answered_and_closed() -> None:
    board = FakeBoard()
    answer_author(board, "7", "turned_down")
    assert len(board.comments) == 1
    assert board.closed
    assert (board.title, board.body) == ("Outside title", "Outside text")


def test_the_answer_is_written_once_across_a_restart() -> None:
    board = FakeBoard(fail_once=True)
    with pytest.raises(SendFailedError):
        answer_author(board, "7", "accepted")
    assert board.comments == []
    assert answer_author(board, "7", "accepted")
    assert not answer_author(board, "7", "accepted")
    assert len(board.comments) == 1
