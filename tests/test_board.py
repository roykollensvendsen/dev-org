"""Board selection: the next clear, eligible issue (the loop's choice).

src/dev_org/core/board.py chooses the next delivery from the open issues:
a delivery (not an epic), no open PR/branch, no human decision needed, and
the highest priority first. These tests pin the selection rules so the
loop cannot be silently widened.
"""

from __future__ import annotations

from dev_org.core.board import BoardIssue, eligible, select


def issue(number: str, **kwargs: object) -> BoardIssue:
    """A board issue with the given fields, defaults for the rest."""
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset(kwargs.get("labels", ())),  # type: ignore[arg-type]
        has_open_pr=bool(kwargs.get("has_open_pr", False)),
        has_branch=bool(kwargs.get("has_branch", False)),
    )


def test_an_epic_is_not_eligible():
    result = eligible(issue("1", labels=("type:epic",)))
    assert result is not None
    assert "epic" in result


def test_an_issue_with_an_open_pr_is_not_eligible():
    result = eligible(issue("2", has_open_pr=True))
    assert result is not None
    assert "PR" in result


def test_a_policy_change_needs_a_human_decision():
    result = eligible(issue("3", labels=("area:policy",)))
    assert result is not None
    assert "human" in result


def test_a_plain_delivery_is_eligible():
    assert eligible(issue("4", labels=("type:delivery",))) is None


def test_select_picks_the_highest_priority_eligible_issue():
    board = [
        issue("10", labels=("prio:3",)),
        issue("11", labels=("prio:1",)),  # highest priority wins
        issue("12", labels=("type:epic",)),  # not eligible
        issue("13", has_open_pr=True),  # not eligible
    ]
    chosen = select(board)
    assert chosen is not None
    assert chosen.external_id == "11"


def test_select_returns_none_when_nothing_is_eligible():
    board = [issue("20", labels=("type:epic",)), issue("21", has_open_pr=True)]
    assert select(board) is None


def test_select_defaults_priority_when_no_label():
    board = [
        issue("30", labels=("type:delivery",)),
        issue("31", labels=("prio:1",)),
    ]
    chosen = select(board)
    assert chosen is not None
    assert chosen.external_id == "31"  # explicit prio:1 beats the default
