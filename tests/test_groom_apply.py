"""Carrying out a standing groom proposal behaves as before it went through the door (issue #3921)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from dev_org.core.plan.groom.groom_door import (
    READY_LABEL,
    BoardIssue,
    GroomNeed,
    SplitError,
    SplitProposalRefusedError,
)
from dev_org.entries.commands.work import groom_apply

if TYPE_CHECKING:
    from datetime import datetime


class Board:
    """Records what writing a groomed section does."""

    def __init__(self) -> None:
        self.updates: list[tuple[str, dict[str, object]]] = []
        self.labels: list[tuple[str, str]] = []

    def issue_comments(self, _external_id: str) -> list[str]:
        return ["a proposal"]

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.updates.append((external_id, fields))

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.append((external_id, label))


@dataclass(frozen=True)
class Groomed:
    body: str


@dataclass(frozen=True)
class Result:
    status: str


def _need(kind: str = "groom") -> GroomNeed:
    return GroomNeed(BoardIssue(external_id="GH-7", title="seven"), kind)  # type: ignore[arg-type]


def test_a_groomed_issue_gets_its_body_and_the_ready_label(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(groom_apply, "groomed_issue", lambda *_args: Groomed("new body"))
    board = Board()
    assert groom_apply.apply_standing_section(board, _need(), ())
    assert board.updates == [("GH-7", {"body": "new body"})]
    assert board.labels == [("GH-7", READY_LABEL)]


def test_an_issue_that_does_not_pass_is_left_untouched(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(groom_apply, "groomed_issue", lambda *_args: None)
    board = Board()
    assert not groom_apply.apply_standing_section(board, _need(), ())
    assert board.updates == []
    assert board.labels == []


def test_a_split_is_tried_dry_then_carried_out(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, bool]] = []

    def split(_board: object, number: str, *, now: datetime, dry_run: bool = False) -> Result:
        assert now.tzinfo is not None
        calls.append((number, dry_run))
        return Result("carried_out")

    monkeypatch.setattr(groom_apply, "carry_out_split", split)
    assert groom_apply.carry_out_standing_split(object(), _need("split"))  # type: ignore[arg-type]
    assert calls == [("7", True), ("7", False)]


def test_a_refused_split_raises_for_a_new_proposal(monkeypatch: pytest.MonkeyPatch) -> None:
    def split(*_args: object, **_kwargs: object) -> Result:
        msg = "the children overlap"
        raise SplitError(msg)

    monkeypatch.setattr(groom_apply, "carry_out_split", split)
    with pytest.raises(SplitProposalRefusedError):
        groom_apply.carry_out_standing_split(object(), _need("split"))  # type: ignore[arg-type]
