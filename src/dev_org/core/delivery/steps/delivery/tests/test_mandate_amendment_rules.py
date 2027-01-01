"""Pin how a review of a pull request amends the next attempt's mandate.

Each test names one way a review is left out of the amendment, or one way
its line comments are written, so the split into small rules (issue #2354)
keeps the verdict and the text exactly as they were.
"""

from __future__ import annotations

from dev_org.core.delivery.steps.delivery.merge_event import review_mandate_amendment


def _requested(body: str = "Fix it", **extra: object) -> dict[str, object]:
    review: dict[str, object] = {"state": "CHANGES_REQUESTED", "user": "roy", "body": body}
    review.update(extra)
    return review


def test_no_review_amends_nothing() -> None:
    assert review_mandate_amendment([], operator_login="roy") == ""


def test_a_review_that_does_not_request_changes_amends_nothing() -> None:
    reviews = [{"state": "APPROVED", "user": "roy", "body": "Fine"}]
    assert review_mandate_amendment(reviews, operator_login="roy") == ""


def test_a_review_with_no_state_amends_nothing() -> None:
    assert review_mandate_amendment([{"user": "roy", "body": "Hm"}], operator_login="roy") == ""


def test_a_review_by_someone_else_amends_nothing() -> None:
    reviews = [_requested(user="someone")]
    assert review_mandate_amendment(reviews, operator_login="roy") == ""


def test_the_state_is_read_without_regard_to_case() -> None:
    reviews = [_requested(state="changes_requested")]
    assert review_mandate_amendment(reviews, operator_login="roy") == "Fix it"


def test_without_an_operator_login_any_author_counts() -> None:
    assert review_mandate_amendment([_requested(user="someone")]) == "Fix it"


def test_only_the_newest_requesting_review_is_used() -> None:
    reviews = [_requested("Old"), _requested("New"), {"state": "APPROVED", "user": "roy"}]
    assert review_mandate_amendment(reviews, operator_login="roy") == "New"


def test_line_comments_are_written_with_their_location() -> None:
    comments = [
        {"path": "a.py", "line": 3, "body": " Rename this "},
        {"path": "b.py", "body": "No line"},
        {"line": 7, "body": "No path"},
        {"path": "c.py", "line": 1, "body": "   "},
        "not a mapping",
    ]
    reviews = [_requested("  Please fix  ", line_comments=comments)]
    assert review_mandate_amendment(reviews, operator_login="roy") == (
        "Please fix\n- a.py:3 Rename this\n- b.py No line\n- No path"
    )


def test_line_comments_that_are_not_a_list_are_ignored() -> None:
    reviews = [_requested(line_comments="oops")]
    assert review_mandate_amendment(reviews, operator_login="roy") == "Fix it"


def test_an_empty_body_leaves_only_the_comments() -> None:
    reviews = [_requested("", line_comments=[{"path": "a.py", "line": 2, "body": "X"}])]
    assert review_mandate_amendment(reviews, operator_login="roy") == "- a.py:2 X"
