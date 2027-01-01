"""The words lane: one lead session, and the words to it (VOICE-R2, VOICE-E9).

These drive the words lane of the voice page: dev-org names one lead
session of a kind the bridge can reach, with an address the bridge knows,
and carries the operator's words to it word for word, after "From the
operator, by voice:", kept unchanged (OD-VOICE-5, VOICE-R2). A request to
approve a merge or a split, to merge, close or delete, or to stop one
delivery is never passed on: it is answered by ``devorg_needs_me`` with
the issue (VOICE-R2). The bridge itself, playing the words and holding the
address, is the operator's separate program and is not exercised here.
"""

from __future__ import annotations

import json
import pathlib
from datetime import UTC, datetime
from typing import Any

from dev_org.core.run.sessions.lead_session import (
    FROM_OPERATOR,
    LEAD_KIND,
    LeadService,
    LeadSession,
    LeadStore,
    classify_words,
)

ROOT = pathlib.Path(__file__).resolve().parents[5]
NOW = datetime(2026, 12, 2, 8, 31, tzinfo=UTC)


class _SpySink:
    """A fake sink recording every word it is asked to deliver."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def deliver_words(self, *, address: str, text: str) -> str:
        self.calls.append((address, text))
        return "msg-1"


def _service(tmp_path: pathlib.Path, sink: Any | None = None) -> LeadService:
    """A lead service over a throwaway state dir, with its own sink and clock."""
    return LeadService(store=LeadStore(tmp_path / "state"), sink=sink, now=NOW)


def test_dev_org_names_one_lead_and_gives_the_bridge_its_address(tmp_path: pathlib.Path) -> None:
    """OD-VOICE-5: one lead of a reachable kind, with a known address."""
    service = _service(tmp_path)
    lead = service.name("ses-lead-123")
    assert isinstance(lead, LeadSession)
    assert lead.kind == LEAD_KIND  # of a kind the bridge can reach
    assert lead.address == "ses-lead-123"
    assert lead.started_at == "2026-12-02T08:31:00Z"
    # The address is a durable record the bridge reads.
    record = json.loads((tmp_path / "state" / "voice" / "lead.json").read_text())
    assert record == {"kind": LEAD_KIND, "address": "ses-lead-123", "started_at": "2026-12-02T08:31:00Z"}
    # Naming again replaces the lead with that one.
    again = service.name("ses-lead-456")
    current = service.current()
    assert current is not None
    assert current.address == "ses-lead-456"
    assert again.address == "ses-lead-456"


def test_words_are_carried_word_for_word_after_the_voice_prefix(tmp_path: pathlib.Path) -> None:
    """VOICE-R2, VOICE-E9: words to the lead, prefixed and kept unchanged."""
    sink = _SpySink()
    service = _service(tmp_path, sink)
    service.name("ses-lead-123")
    decision = service.carry("split the export issue so the plain download comes first")
    assert decision.carried_to_lead is True
    assert decision.needs_me is False
    assert decision.text == (
        "From the operator, by voice: split the export issue so the plain download comes first"
    )
    # The sink received the prefixed words, word for word, to the lead's address.
    assert sink.calls == [
        (
            "ses-lead-123",
            "From the operator, by voice: split the export issue so the plain download comes first",
        )
    ]


def test_a_reply_from_the_lead_comes_back_as_news(tmp_path: pathlib.Path) -> None:
    """VOICE-R2, VOICE-E9: the lead's reply is carried back as a news item."""
    service = _service(tmp_path)
    reply = service.lead_reply(
        "Noted on issue 16. The proposed split now starts with the plain download, and waits for your yes."
    )
    assert reply == (
        "Noted on issue 16. The proposed split now starts with the plain download, and waits for your yes."
    )


def test_a_request_to_approve_is_never_passed_on_and_answers_with_needs_me(tmp_path: pathlib.Path) -> None:
    """VOICE-R2: approving is not passed on; it is answered by needs_me."""
    sink = _SpySink()
    service = _service(tmp_path, sink)
    service.name("ses-lead-123")
    decision = service.carry("Approve the split of sixteen")
    assert decision.needs_me is True
    assert decision.carried_to_lead is False
    assert decision.reason == "decide_class"
    assert decision.issue == 16  # the issue for devorg_needs_me
    assert sink.calls == []  # nothing was passed to the lead


def test_a_request_to_merge_close_delete_or_stop_is_never_passed_on(tmp_path: pathlib.Path) -> None:
    """VOICE-R2: merge, close, delete, stop are all decide-class, never carried."""
    sink = _SpySink()
    service = _service(tmp_path, sink)
    service.name("ses-lead-123")
    for words in (
        "merge thirteen",
        "close issue 12",
        "delete the branch for 16",
        "stop thirteen",
        "throw thirteen's work away",
    ):
        decision = service.carry(words)
        assert decision.needs_me is True, words
        assert decision.carried_to_lead is False, words
        assert sink.calls == [], words


def test_word_that_shapes_a_proposal_is_passed_on(tmp_path: pathlib.Path) -> None:
    """VOICE-R2: words that shape a proposal, such as a split design, are passed on."""
    sink = _SpySink()
    service = _service(tmp_path, sink)
    service.name("ses-lead-123")
    decision = service.carry("For the split of sixteen, put the plain download first and the export later")
    assert decision.carried_to_lead is True
    assert decision.needs_me is False
    assert sink.calls
    assert "From the operator, by voice:" in sink.calls[0][1]


def test_there_is_no_lead_nothing_is_carried(tmp_path: pathlib.Path) -> None:
    """Before dev-org names a lead, there is nowhere to carry the words."""
    service = _service(tmp_path)
    decision = service.carry("split the export issue")
    assert decision.reason == "no_lead"
    assert decision.carried_to_lead is False


def test_classify_words_directly(tmp_path: pathlib.Path) -> None:
    """The classifier alone names what is carried and what is not (VOICE-R2)."""
    del tmp_path
    plain = classify_words("tell dev-org to reconsider the ordering")
    assert plain.carried_to_lead is True
    assert plain.needs_me is False
    refusal = classify_words("Approve sixteen")
    assert refusal.needs_me is True
    assert refusal.reason == "decide_class"
    empty = classify_words("   ")
    assert empty.reason == "empty"
    assert empty.needs_me is False
    assert empty.carried_to_lead is False


def test_carrying_without_a_sink_reports_no_way_to_deliver(tmp_path: pathlib.Path) -> None:
    """The words are still the lead's, but no sink was supplied to reach it."""
    service = _service(tmp_path, None)
    service.name("ses-lead-123")
    decision = service.carry("split the export issue")
    assert decision.reason == "no_sink"
    assert decision.text
    assert decision.text.startswith(FROM_OPERATOR)
