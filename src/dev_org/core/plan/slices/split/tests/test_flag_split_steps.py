"""Marking an issue as too large happens in small steps, as before (issue #2584)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.plan.slices.split import SplitFlag, SplitPart, SplitProposal, carry_out, flag_split_needs
from dev_org.core.plan.slices.split.proposal import ANSWERED_MARKER, SPLIT_MARKER
from dev_org.core.plan.slices.split.render import render_ask_split_note, render_renamed_title_comment
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from collections.abc import Callable

_LIMIT = 10
_LONG = "The orders page needs an export that also totals by customer and day"
_SHORT = "The orders page has an export"
_FOUR = "## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n- [ ] Three.\n- [ ] Four.\n"
_TWO = "## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n"
_DELIVERY = frozenset({"type:delivery"})
_MARKED = frozenset({"type:delivery", "needs:split"})
_FOUR_REASON = "4 acceptance criteria (a slice keeps at most 3)"
_TITLE_REASON = "a title of 68 characters (a slice keeps at most 60)"
_OFFER = "**Needs you: a split.** #7 has too much work for one slice to finish: "
_ASKED = "**Needs you: a split.** The operator asked for a split of #7."
_READ_ON = " Read the proposed split below, then say yes with `dev-org approve 7`."
_PROPOSAL = SplitProposal(
    kind="split",
    parts=(
        SplitPart(part=1, criteria=(1, 2), issue=7),
        SplitPart(
            part=2,
            criteria=(3, 4),
            title="The export has one row for each order line",
            depends_on=(7,),
            expected_files=("shop/export.py",),
        ),
    ),
)


@dataclass
class _Board:
    """One issue on a board that keeps every write in the order it was made."""

    issue: BoardIssue
    comments: list[str] = field(default_factory=list)
    writes: list[tuple[str, object]] = field(default_factory=list)

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "body": self.issue.body, "labels": list(self.issue.labels)}

    def issue_comments(self, external_id: str) -> list[str]:
        assert external_id == self.issue.external_id
        return list(self.comments)

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.writes.append((f"update {external_id}", fields))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append(body)
        self.writes.append((f"comment {external_id}", body))

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.writes.append((f"label {external_id}", label))

    def remove_issue_label(self, external_id: str, label: str) -> None:
        self.writes.append((f"unlabel {external_id}", label))


@dataclass(frozen=True)
class _Case:
    """One issue, the engines wired for it, and what the pass must do."""

    issue: dict[str, Any] = field(default_factory=dict)
    comments: tuple[str, ...] = ()
    propose: Callable[[str], SplitProposal | None] | None = None
    shorten: Callable[[str], str | None] | None = None
    flags: tuple[SplitFlag, ...] = ()
    writes: tuple[tuple[str, object], ...] = ()


def _flag(status: str, *reasons: str) -> tuple[SplitFlag, ...]:
    return (SplitFlag(external_id="7", status=status, reasons=reasons),)


def _note(paragraph: str, proposal: SplitProposal | None = None) -> tuple[str, object]:
    return ("comment 7", render_ask_split_note(7, proposal=proposal, first_paragraph=paragraph))


_LABEL = ("label 7", "needs:split")

_CASES = {
    "skipped: an epic": _Case(issue={"labels": frozenset({"type:epic", "needs:split"})}),
    "skipped: an open pull request": _Case(issue={"has_open_pr": True, "labels": _MARKED}),
    "skipped: a branch": _Case(issue={"has_branch": True, "labels": _MARKED}),
    "skipped: no issue number": _Case(issue={"external_id": "draft-7"}),
    "skipped: already offered": _Case(issue={"labels": _MARKED}, comments=(SPLIT_MARKER,)),
    "skipped: already answered": _Case(issue={"labels": _MARKED}, comments=(ANSWERED_MARKER,)),
    "skipped: within every count": _Case(issue={"body": _TWO}),
    "renamed": _Case(
        issue={"title": _LONG, "body": _TWO},
        propose=lambda _id: _PROPOSAL,
        shorten=lambda _old: f" {_SHORT} ",
        flags=_flag("renamed", _TITLE_REASON),
        writes=(
            ("update 7", {"title": _SHORT}),
            ("comment 7", render_renamed_title_comment(issue=7, old_title=_LONG, new_title=_SHORT)),
        ),
    ),
    "flagged without a proposal": _Case(
        flags=_flag("flagged", _FOUR_REASON),
        writes=(_LABEL, _note(f"{_OFFER}{_FOUR_REASON}."), _LABEL),
    ),
    "flagged without a proposal: two reasons": _Case(
        issue={"title": _LONG},
        shorten=lambda _old: _SHORT,
        flags=_flag("flagged", _FOUR_REASON, _TITLE_REASON),
        writes=(_LABEL, _note(f"{_OFFER}{_FOUR_REASON}; {_TITLE_REASON}."), _LABEL),
    ),
    "flagged without a proposal: marked by the operator": _Case(
        issue={"title": _LONG, "body": _TWO, "labels": _MARKED},
        shorten=lambda _old: _SHORT,
        flags=_flag("flagged", _TITLE_REASON),
        writes=(_note(_ASKED), _LABEL),
    ),
    "flagged with a proposal": _Case(
        propose=lambda external_id: _PROPOSAL if external_id == "7" else None,
        flags=_flag("proposed", _FOUR_REASON),
        writes=(_LABEL, _note(f"{_OFFER}{_FOUR_REASON}.{_READ_ON}", _PROPOSAL), _LABEL),
    ),
    "flagged with a proposal: marked by the operator": _Case(
        issue={"labels": _MARKED},
        propose=lambda _id: _PROPOSAL,
        flags=_flag("proposed", _FOUR_REASON),
        writes=(_note(f"{_ASKED}{_READ_ON}", _PROPOSAL), _LABEL),
    ),
    "flagged with a proposal: the engine has none": _Case(
        propose=lambda _id: None,
        flags=_flag("proposed", _FOUR_REASON),
        writes=(_LABEL, _note(f"{_OFFER}{_FOUR_REASON}.{_READ_ON}"), _LABEL),
    ),
}


@pytest.mark.parametrize("name", _CASES)
def test_each_way_an_issue_is_flagged_is_kept(name: str) -> None:
    case = _CASES[name]
    facts = {"external_id": "7", "title": "Export", "labels": _DELIVERY, "body": _FOUR, **case.issue}
    issue = BoardIssue(**facts)
    board = _Board(issue, comments=list(case.comments))
    flags = flag_split_needs(board, [issue], propose=case.propose, shorten_title=case.shorten)
    assert flags == list(case.flags)
    assert board.writes == list(case.writes)


def test_no_function_that_carries_out_a_split_is_over_ten() -> None:
    path = Path(carry_out.__file__)
    facts = PythonAdapter().read(path.parents[3], path)
    steps = {function.name: function.complexity or 0 for function in facts.functions or ()}
    assert {"flag_split_needs", "carry_out_split"} <= steps.keys()
    assert {name: count for name, count in steps.items() if count > _LIMIT} == {}
    assert "noqa" not in path.read_text(encoding="utf-8")
