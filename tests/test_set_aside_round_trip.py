"""An issue that gave up goes the whole way: held, tried once more, set aside and back (issue #4496)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.test_flow_diagnosis import _twentieth
from tests.test_set_aside import _Groomer, _set_aside_groomer, _StoppedBoard

from dev_org.core.issue_diagnosis import IssueDiagnosis
from dev_org.core.labels import NEEDS_HUMAN_LABEL, READY_LABEL, STOPPED_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable

LESSON = "2236"


class _DiagnosedBoard(_StoppedBoard):
    """The same fake board, which also files the lesson the diagnosis asks for."""

    def fetch_changes(self) -> list[dict[str, object]]:
        return []

    def create_issue(self, **_fields: object) -> str:
        return LESSON


def _held_by_diagnosis() -> _Groomer:
    """An issue the real diagnosis stopped, after one dev-org step failed the same way each time."""
    board = _DiagnosedBoard(comments=[], labels={READY_LABEL})
    records = _twentieth()[:6]
    IssueDiagnosis(read=lambda: records, board=board, emit=lambda _kind, _data: None).after_delivery(2020)
    return _Groomer(board)


def test_a_step_that_keeps_failing_stops_the_issue_without_asking_the_owner() -> None:
    """Acceptance 1: the diagnosis itself puts ``stopped`` on the issue, never ``needs:human``."""
    board = _held_by_diagnosis().board
    assert STOPPED_LABEL in board.labels
    assert NEEDS_HUMAN_LABEL not in board.labels
    assert not any(NEEDS_HUMAN_LABEL in comment for comment in board.comments)


def test_an_issue_the_diagnosis_stopped_is_set_aside_for_its_lesson_after_one_round() -> None:
    """Acceptance 2: the real hold comment gives the set-aside its cause and the issue it waits for."""
    groomer = _held_by_diagnosis()
    assert groomer.run() == ["rewrite"]
    assert "`step-fails`" in groomer.board.body
    groomer.board.labels = {STOPPED_LABEL}
    assert groomer.run() == ["set_aside"]
    record = groomer.events("backlog.set_aside")[0]
    assert (record["cause"], record["waits_for"]) == ("step-fails", LESSON)
    assert groomer.run() == []
    groomer.board.closed.add(LESSON)
    assert groomer.run() == ["return"]


def _edit(groomer: _Groomer) -> None:
    groomer.board.body = groomer.board.body.replace("A coupling.", "A smaller coupling.")


def _close_lesson(groomer: _Groomer) -> None:
    groomer.board.closed.add(LESSON)


def _take_label_off(groomer: _Groomer) -> None:
    groomer.board.labels.discard(STOPPED_LABEL)


@pytest.mark.parametrize(
    ("bring_back", "actions"),
    [(_edit, ["return"]), (_close_lesson, ["return"]), (_take_label_off, [])],
    ids=["text-changed", "awaited-issue-closed", "label-taken-off"],
)
def test_each_of_the_three_ways_brings_a_set_aside_issue_back(
    bring_back: Callable[[_Groomer], None], actions: list[str]
) -> None:
    """Acceptance 3: the issue stays put until one of the three happens, and is then free to pick."""
    groomer = _held_by_diagnosis()
    groomer.run()
    groomer.board.labels.add(STOPPED_LABEL)
    assert groomer.run() == ["set_aside"]
    assert groomer.run() == []
    bring_back(groomer)
    assert groomer.run() == actions
    assert groomer.board.labels == {READY_LABEL}


def test_a_closed_issue_the_cause_does_not_wait_for_changes_nothing() -> None:
    """Acceptance 3: only the awaited issue counts; another one closing leaves the issue set aside."""
    groomer = _set_aside_groomer()
    groomer.board.closed.add("9999")
    assert groomer.run() == []
    assert groomer.board.labels == {STOPPED_LABEL}
