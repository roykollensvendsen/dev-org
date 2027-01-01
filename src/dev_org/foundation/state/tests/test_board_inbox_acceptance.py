"""The inbox rule's acceptance, one test per criterion (issue #4453).

Epic #4283: an issue written by someone other than the owner or dev-org must
wait in the inbox until the owner accepts it. The board read and the pick
already carry this rule; these tests pin each acceptance criterion of the
delivery by number, so a change to the rule fails the right test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.foundation.state.tests.test_board_inbox import _payload, _read, _skips
from dev_org.model.board.board import slice_reasons
from dev_org.model.board.board_holds import INBOX_REASON

if TYPE_CHECKING:
    import pytest


def test_criterion_one_holds_a_strangers_issue_with_the_inbox_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stranger's issue is not picked, and its reason is the inbox one."""
    issues = _read(monkeypatch, [_payload(9, "stranger")])
    assert issues[0].in_inbox is True
    assert slice_reasons(issues[0])[0] == INBOX_REASON
    chosen, _ = _skips(issues)
    assert chosen is None


def test_criterion_two_picks_a_strangers_issue_once_the_owner_accepts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The owner's accepted label lets a stranger's issue through the gate."""
    issues = _read(monkeypatch, [_payload(10, "stranger", "accepted")])
    assert issues[0].in_inbox is False
    chosen, _ = _skips(issues)
    assert chosen is not None
    assert chosen.external_id == "10"


def test_criterion_three_pins_the_owner_stranger_and_accepted_cases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On one board the owner's issue wins, the stranger's waits, the accepted one stays eligible."""
    issues = _read(
        monkeypatch,
        [_payload(11, "roy"), _payload(12, "stranger"), _payload(13, "stranger", "accepted")],
    )
    assert issues[1].in_inbox is True
    assert issues[2].in_inbox is False
    chosen, _ = _skips(issues)
    assert chosen is not None
    assert chosen.external_id == "11"
