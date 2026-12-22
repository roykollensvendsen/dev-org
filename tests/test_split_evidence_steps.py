"""Asking for a split after two failed tries happens in small steps, as before (issue #2742)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from dev_org.core.board import BoardIssue
from dev_org.core.split import ANSWERED_MARKER, SPLIT_MARKER, SplitFlag
from dev_org.core.split_evidence import AttemptEnding, flag_split_on_evidence

_READY = frozenset({"type:delivery", "ready"})
_BODY = "## Acceptance criteria\n\n- [ ] The export has a header.\n- [ ] The totals add up.\n"
_OWNER_BODY = "## Acceptance criteria\n\n- [ ] The export has a header.\n- [ ] It runs on a second machine.\n"
_DRAFT = AttemptEnding(finished=False, reason="ended as a draft")
_UNMET = AttemptEnding(finished=False, unmet=(1, 2), reason="ran out of time")
_OWNER_RUN = AttemptEnding(finished=False, unmet=(1, 2), owner_run=(1,), reason="ran out of time")
_MERGED = AttemptEnding(finished=True)
_REFUSED_TEXT = AttemptEnding(finished=False, reason="fails the pr-body check")
_TWICE = (_DRAFT, _UNMET)


@dataclass
class _Board:
    """One issue on a board that keeps every write in the order it was made."""

    issue: BoardIssue
    comments: list[str] = field(default_factory=list)
    writes: list[tuple[str, str]] = field(default_factory=list)

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "body": self.issue.body, "labels": list(self.issue.labels)}

    def issue_comments(self, external_id: str) -> list[str]:
        assert external_id == self.issue.external_id
        return list(self.comments)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append(body)
        self.writes.append((f"comment {external_id}", body))

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.writes.append((f"label {external_id}", label))

    def remove_issue_label(self, external_id: str, label: str) -> None:
        self.writes.append((f"unlabel {external_id}", label))


def _run(
    history: tuple[AttemptEnding, ...] | None, *comments: str, **facts: Any
) -> tuple[_Board, list[SplitFlag]]:
    """Run the pass over one issue that would be flagged but for the given facts."""
    given = {"external_id": "7", "title": "Export", "labels": _READY, "body": _BODY, **facts}
    issue = BoardIssue(**given)
    board = _Board(issue, comments=list(comments))
    endings = {} if history is None else {issue.external_id: history}
    return board, flag_split_on_evidence(board, [issue], endings=endings)


@dataclass(frozen=True)
class _LeftAlone:
    """What sets one issue apart from an issue that is flagged."""

    facts: dict[str, Any] = field(default_factory=dict)
    comments: tuple[str, ...] = ()
    history: tuple[AttemptEnding, ...] | None = _TWICE


_LEFT_ALONE = {
    "a non-numeric id": _LeftAlone({"external_id": "draft-7"}),
    "an epic": _LeftAlone({"labels": _READY | {"type:epic"}}),
    "an open pull request": _LeftAlone({"has_open_pr": True}),
    "an existing branch": _LeftAlone({"has_branch": True}),
    "already marked needs:split": _LeftAlone({"labels": _READY | {"needs:split"}}),
    "an earlier split note": _LeftAlone(comments=("Thanks.", f"Split?\n\n{SPLIT_MARKER}\n")),
    "an answered split note": _LeftAlone(comments=(f"Yes.\n\n{ANSWERED_MARKER}\n",)),
    "no history": _LeftAlone(history=None),
    "an empty history": _LeftAlone(history=()),
    "no reason: only one unfinished attempt": _LeftAlone(history=(_DRAFT,)),
    "no reason: the last attempt finished": _LeftAlone(history=(_DRAFT, _DRAFT, _MERGED)),
    "no reason: a finished attempt between": _LeftAlone(history=(_DRAFT, _MERGED, _DRAFT)),
    "no reason: dev-org's own step failed": _LeftAlone(history=(_DRAFT, _REFUSED_TEXT)),
}


@pytest.mark.parametrize("kind", _LEFT_ALONE)
def test_an_issue_left_alone_gets_no_label_and_no_comment(kind: str) -> None:
    case = _LEFT_ALONE[kind]
    board, flags = _run(case.history, *case.comments, **case.facts)
    assert flags == []
    assert board.writes == []
