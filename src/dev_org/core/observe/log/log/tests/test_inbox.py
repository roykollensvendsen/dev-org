"""An issue a stranger opens waits in the owner's inbox (epic #4283, issue #4376).

The board read marks an issue whose author is neither the owner nor dev-org
(issue #4453), and the loop's selection skips it with the reason "waits for
the owner in the inbox". These tests run that path through the loop: a
stranger's issue waits, one the owner accepted is picked, one turned down is
never picked, and each decision is one journal record.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.log.log import FileLogStore
from dev_org.core.observe.log.log.schema import word_for
from dev_org.core.plan.groom import inbox
from dev_org.foundation.state.tests.test_board_inbox import _payload, _read
from dev_org.model.board.board_holds import INBOX_REASON

if TYPE_CHECKING:
    import pathlib

    from dev_org.model.board.board import BoardIssue

Events = list[tuple[str, dict[str, object]]]


def _loop(issues: list[BoardIssue], events: Events, delivered: list[str]) -> BoardLoop:
    """A loop over the board the gateway read, recording its events and deliveries."""
    return BoardLoop(
        fetch=lambda: issues,
        deliver=lambda chosen: delivered.append(chosen.external_id),
        on_event=lambda kind, payload: events.append((kind, payload)),
    )


def _strangers_ready(issues: list[BoardIssue]) -> list[BoardIssue]:
    """The board as if the stranger added ``ready`` themselves, which accepts nothing (issue #6774).

    The test suite fakes every ``ready`` as the owner's, and the owner's
    ``ready`` now takes an issue out of the inbox.
    """
    return [replace(issue, ready_by_operator=False) for issue in issues]


def _skip_reasons(events: Events) -> dict[object, object]:
    return {
        payload.get("external_id"): payload.get("reason")
        for kind, payload in events
        if kind == "loop.skipped"
    }


def test_an_outside_issue_waits_in_the_inbox(monkeypatch: pytest.MonkeyPatch) -> None:
    """The loop skips a stranger's issue with the inbox reason (AC1)."""
    events: Events = []
    delivered: list[str] = []
    loop = _loop(_strangers_ready(_read(monkeypatch, [_payload(7, "stranger")])), events, delivered)

    assert loop.run_once() is None
    assert delivered == []
    assert _skip_reasons(events)["7"] == INBOX_REASON == "waits for the owner in the inbox"


def test_an_accepted_issue_leaves_the_inbox(monkeypatch: pytest.MonkeyPatch) -> None:
    """The owner's ``accepted`` label makes a stranger's issue eligible (AC2)."""
    delivered: list[str] = []
    loop = _loop(_read(monkeypatch, [_payload(8, "stranger", "accepted")]), [], delivered)

    chosen = loop.run_once()

    assert chosen is not None
    assert chosen.external_id == "8"
    assert delivered == ["8"]


def test_a_turned_down_issue_is_never_picked(monkeypatch: pytest.MonkeyPatch) -> None:
    """An issue the owner turned down never gets the label, so no cycle picks it (AC2)."""
    events: Events = []
    delivered: list[str] = []
    loop = _loop(_strangers_ready(_read(monkeypatch, [_payload(9, "stranger")])), events, delivered)

    for _cycle in range(3):
        assert loop.run_once() is None
    assert delivered == []


def test_an_inbox_decision_is_journalled(tmp_path: pathlib.Path) -> None:
    """One inbox decision is one record with the issue, who decided and when (AC3)."""
    store = FileLogStore(tmp_path)

    record = inbox.decide(store, project="example/shop", issue=7, decision=inbox.ACCEPTED, decided_by="roy")

    assert record.event_type == "inbox.decided"
    assert record.issue == 7
    assert record.payload["decision"] == inbox.ACCEPTED
    assert record.payload["decided_by"] == "roy"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", record.occurred_at)


def test_a_decision_reads_as_its_word_for_people() -> None:
    """The journal's word for a decision names accepted or turned down (AC3)."""
    assert word_for("inbox.decided", {"decision": inbox.ACCEPTED}) == "accepted"
    assert word_for("inbox.decided", {"decision": inbox.TURNED_DOWN}) == "turned down"


def test_an_unknown_decision_is_refused(tmp_path: pathlib.Path) -> None:
    """Only accepted or turned down may reach the journal."""
    with pytest.raises(ValueError, match="accepted or turned_down"):
        inbox.decide(
            FileLogStore(tmp_path), project="example/shop", issue=7, decision="maybe", decided_by="roy"
        )
