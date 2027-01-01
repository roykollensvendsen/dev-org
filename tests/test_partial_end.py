"""An out-of-time attempt ends partial or no_change (DEL-R6, DEL-R12)."""

from __future__ import annotations

from dev_org.core.delivery.attempts.partial_end import (
    body_keeps_issue_open,
    closing_sentences,
    out_of_time_end,
)
from dev_org.model.board.issue_line import NOT_FINISHED, last_lines


def test_out_of_time_with_work_opens_partial_draft_and_asks_split() -> None:
    end = out_of_time_end(419, changed=True, checks_passed=False)
    assert end.outcome == "partial"
    assert end.labels == ("partial", "needs:split")
    assert end.retry is False
    assert end.question is not None
    assert "checks failed" in end.question
    assert "#419" in end.question
    passed = out_of_time_end(419, changed=True, checks_passed=True)
    assert passed.question is not None
    assert "checks passed" in passed.question


def test_out_of_time_without_change_ends_failed_no_change() -> None:
    end = out_of_time_end(419, changed=False, checks_passed=True)
    assert (end.outcome, end.reason, end.labels, end.question) == ("FAILED", "no_change", (), None)


def test_not_before_closing_word_still_counts_as_closing() -> None:
    body = "Out of time, so it does not close #419."
    assert closing_sentences(body)
    assert not body_keeps_issue_open(body)


def test_partial_draft_body_holds_no_closing_word_before_the_number() -> None:
    assert body_keeps_issue_open(last_lines("GH-419", NOT_FINISHED))
