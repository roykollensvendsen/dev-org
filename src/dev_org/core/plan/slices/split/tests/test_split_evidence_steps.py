"""Asking for a split after two failed tries happens in small steps, as before (issue #2742)."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.plan.groom import split_evidence
from dev_org.core.plan.groom.split_evidence import AttemptEnding, flag_split_on_evidence
from dev_org.core.plan.slices.split import ANSWERED_MARKER, SPLIT_MARKER, SplitFlag
from dev_org.model.board.board import BoardIssue

_LIMIT = 10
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


_TWO_TRIES = "it ended unfinished two times in a row: attempt 1: ended as a draft; attempt 2: ran out of time"
_UNMET_REASON = "still unmet in the last draft: criterion 1 and 2"
_OWNER_REASON = "owner-run (needs a machine or hands dev-org cannot reach): criterion "
_NOTE_START = """\
**Needs you: a split.** #7 ended unfinished again and again. it ended unfinished
two times in a row: attempt 1: ended as a draft; attempt 2: ran out of time.

Nothing runs on #7 before you answer.

Evidence: it ended unfinished two times in a row: attempt 1: ended as a draft;
attempt 2: ran out of time still unmet in the last draft: criterion 1 and 2
"""
_NOTE_END = """
No split is proposed. Split #7 by hand, then take off `needs:split`.

To split another way: edit the issues yourself, then take off `needs:split`.
<!-- devorg:split -->
"""


def _owner_part(number: int) -> str:
    """The lines a note gains when only the owner can run one criterion."""
    return (
        f"{_OWNER_REASON}{number}\n\n"
        f"An owner-run part: criteria {number}. You run it on your own machine; dev-org does not\npick it.\n"
    )


@dataclass(frozen=True)
class _Flagged:
    """One flagged issue, and the reasons and note lines its owner-run criterion adds."""

    body: str = _BODY
    history: tuple[AttemptEnding, ...] = _TWICE
    owner_reasons: tuple[str, ...] = ()
    owner_lines: str = ""


_FLAGGED = {
    "no criterion is the owner's": _Flagged(),
    "the issue's words name a second machine": _Flagged(
        body=_OWNER_BODY, owner_reasons=(f"{_OWNER_REASON}2",), owner_lines=_owner_part(2)
    ),
    "the last attempt named it": _Flagged(
        history=(_DRAFT, _OWNER_RUN), owner_reasons=(f"{_OWNER_REASON}1",), owner_lines=_owner_part(1)
    ),
    "the last attempt is believed over the issue's words": _Flagged(
        body=_OWNER_BODY,
        history=(_DRAFT, _OWNER_RUN),
        owner_reasons=(f"{_OWNER_REASON}1",),
        owner_lines=_owner_part(1),
    ),
    "only an earlier attempt named it": _Flagged(
        history=(replace(_DRAFT, owner_run=(1,)), _UNMET),
        owner_reasons=(f"{_OWNER_REASON}1",),
        owner_lines=_owner_part(1),
    ),
}


@pytest.mark.parametrize("kind", _FLAGGED)
def test_a_flagged_issue_gets_its_labels_its_note_and_its_flag(kind: str) -> None:
    case = _FLAGGED[kind]
    board, flags = _run(case.history, body=case.body)
    reasons = (_TWO_TRIES, _UNMET_REASON, *case.owner_reasons)
    assert flags == [SplitFlag(external_id="7", status="flagged", reasons=reasons)]
    assert board.writes == [
        ("label 7", "needs:split"),
        ("unlabel 7", "ready"),
        ("comment 7", _NOTE_START + case.owner_lines + _NOTE_END),
        ("label 7", "needs:split"),
    ]


def test_no_function_that_asks_for_a_split_is_over_ten() -> None:
    path = Path(split_evidence.__file__)
    facts = PythonAdapter().read(path.parents[2], path)
    steps = {function.name: function.complexity or 0 for function in facts.functions or ()}
    assert "flag_split_on_evidence" in steps
    assert {name: count for name, count in steps.items() if count > _LIMIT} == {}
    assert "noqa" not in path.read_text(encoding="utf-8")
