"""Every rule that makes an issue wait is reported once, in its own words (issue #2253)."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from dev_org.core.board import BoardIssue, wait_reasons

_FILES = "## Expected files\n- src/x.py\n"


_CLEAR = BoardIssue(external_id="10", title="x", labels=frozenset({"ready"}), body=_FILES)


def _clear(**changes: Any) -> BoardIssue:
    """An issue no rule holds, with the given fields changed."""
    return dataclasses.replace(_CLEAR, **changes)


def test_a_clear_issue_waits_for_nothing() -> None:
    assert wait_reasons(_clear()) == []


_CASES: dict[str, tuple[dict[str, Any], str]] = {
    "policy": (
        {"labels": frozenset({"ready", "area:policy"})},
        "it changes policy or mandate, which needs a human decision",
    ),
    "human": ({"labels": frozenset({"ready", "needs:human"})}, "it needs a human decision"),
    "split": ({"labels": frozenset({"ready", "needs:split"})}, "it must be split before more work runs"),
    "epic": ({"labels": frozenset({"ready", "type:epic"})}, "it is an epic, not a delivery"),
    "not ready": ({"labels": frozenset()}, "it is not labelled ready"),
    "dependency": ({"dependencies": {"7": "open"}}, "it is blocked by open dependencies #7"),
    "no files": ({"body": ""}, "it does not list expected files in its body"),
    "ready by other": ({"ready_by_operator": False}, "ready set by someone else"),
    "edited": ({"edited_by_other": True}, "edited by someone else"),
    "open pr": ({"has_open_pr": True}, "it already has an open PR"),
    "branch": ({"has_branch": True}, "a branch already exists for it"),
}


@pytest.mark.parametrize("name", sorted(_CASES))
def test_each_rule_gives_its_own_words_once(name: str) -> None:
    changes, words = _CASES[name]
    assert wait_reasons(_clear(**changes)) == [words]


def test_an_overlapping_peer_with_a_branch_is_named() -> None:
    peer = BoardIssue(external_id="11", title="y", has_branch=True, body=_FILES)
    assert wait_reasons(_clear(), peers=[peer]) == ["its expected files overlap the open issues #11"]


def test_the_rules_keep_their_reading_order() -> None:
    labels = frozenset({"ready", "policy", "needs:human", "needs:split", "type:epic"})
    issue = _clear(labels=labels, body="", has_open_pr=True, has_branch=True, edited_by_other=True)
    assert wait_reasons(issue) == [
        "it changes policy or mandate, which needs a human decision",
        "it needs a human decision",
        "it must be split before more work runs",
        "it is an epic, not a delivery",
        "it does not list expected files in its body",
        "edited by someone else",
        "it already has an open PR",
        "a branch already exists for it",
    ]
