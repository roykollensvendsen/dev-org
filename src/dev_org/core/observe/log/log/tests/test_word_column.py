"""The word column of a log line holds only the catalogue's words (LOG-R14).

Every view takes a line's word from the record it reads: the log page
works it out with ``word_for``, the delivery window and ``follow`` print
``record.word``. These tests draw a line for every event of the catalogue,
and for one it lacks, and check each word against the catalogue.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import cast

import pytest

from dev_org.core.observe.log.log import LogRecord
from dev_org.core.observe.log.log_catalogue import EVENT_CATALOGUE, UNKNOWN_EVENT_WORD, catalogue_words
from dev_org.core.observe.views.views import delivery_window, log_view

READ_AT = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)

#: The payloads that pick each word of an event with several (LOG-R14):
#: the outcome of the checks and finished events, the inbox's decision.
OUTCOME_PAYLOADS: tuple[dict[str, object], ...] = (
    {},
    {"outcome": "passed"},
    {"outcome": "failed"},
    {"outcome": "partial"},
    {"outcome": "stopped"},
    {"decision": "accepted"},
    {"decision": "turned_down"},
)

#: Where the word column starts on a page line: the time, a gap, the
#: issue column ``#11``, a gap (LOG-R10).
WORD_START = log_view.TIME_WIDTH + len(log_view.GAP) + len("#11") + len(log_view.GAP)


def _record(event_type: str, payload: dict[str, object], word: str | None = None) -> LogRecord:
    """One record as a view reads it from the journal, with a stored word if given."""
    data: dict[str, object] = {
        "event_type": event_type,
        "occurred_at": "2026-12-02T08:00:00Z",
        "issue": 11,
        "payload": payload,
        "source": "dev-org",
    }
    if word is not None:
        data["word"] = word
    return LogRecord.from_dict(data)


def _page_word(record: LogRecord) -> str:
    """The word column of the record's line on the ``dev-org log`` page."""
    form = log_view.EventForm(read_at=READ_AT, issue_width=len("#11"), room=60, indent="")
    line = log_view.event_lines(record, form)[0]
    return line[WORD_START:].split(log_view.GAP)[0].strip()


def check_catalogue_word(event_type: str, word: str) -> None:
    """Fail, naming the word and the event, when the catalogue does not give the event that word."""
    allowed = catalogue_words(event_type)
    if word not in allowed:
        message = f"the line of event {event_type!r} shows the word {word!r}, which the catalogue lacks (it has {allowed})"
        raise AssertionError(message)


def _drawn_words(record: LogRecord) -> tuple[str, str]:
    """The word the log page draws and the word the other views print."""
    return _page_word(record), record.word


def test_every_catalogue_event_draws_its_catalogue_word() -> None:
    """One line per catalogue event shows that event's word, and every word is reached."""
    for event_type, spec in EVENT_CATALOGUE.items():
        reached = set()
        for payload in OUTCOME_PAYLOADS:
            for word in _drawn_words(_record(event_type, payload)):
                check_catalogue_word(event_type, word)
                reached.add(word)
        assert reached == set(cast("list[str]", spec["words"])), event_type


def test_an_event_the_catalogue_lacks_draws_unknown_event() -> None:
    """A line of an event the catalogue lacks reads ``unknown event``, even with a word stored."""
    assert "task.handover" not in EVENT_CATALOGUE
    for stored in (None, "handed over"):
        record = _record("task.handover", {}, word=stored)
        assert _drawn_words(record) == (UNKNOWN_EVENT_WORD, UNKNOWN_EVENT_WORD)
        assert record.text == "task.handover"


def test_a_word_the_catalogue_lacks_fails_naming_the_word_and_the_event() -> None:
    """The check refuses a stray word and names both; a view never prints a stored one."""
    with pytest.raises(AssertionError, match=r"'pr\.merged'.*'bogus'"):
        check_catalogue_word("pr.merged", "bogus")
    with pytest.raises(AssertionError, match=r"'task\.handover'.*'handed over'"):
        check_catalogue_word("task.handover", "handed over")
    record = _record("delivery.picked", {"title": "The cart total includes shipping"}, word="bogus")
    for word in _drawn_words(record):
        check_catalogue_word("delivery.picked", word)
    window = delivery_window.render_delivery_window(
        delivery_window.DeliveryInput(records=[record], issue=11, width=80, height=24, read_at=READ_AT)
    )
    assert not any("bogus" in line for line in window)
