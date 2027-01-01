"""Every event of the log catalogue fits its form, and keeps its text (issue #6087).

LOG-R10 gives an event one first line of at most 80 columns, in four
columns two spaces apart; LOG-R11 fits the narrow form in 40; LOG-R15
loses no text to the width. These tests draw every catalogue word with a
long text and a long detail line through the page itself.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import cast

import pytest

from dev_org.core.observe.log.log import CLAIMED_FIELDS, ENGINE_SOURCED, make_record
from dev_org.core.observe.log.log_catalogue import EVENT_CATALOGUE
from dev_org.core.observe.views.views.log_view import GAP, TIME_WIDTH, WORD_WIDTH, LogView, render

#: A wide issue number, so the issue column is wider than its least (LOG-R10).
ISSUE = 60870
ISSUE_WIDTH = len(f"#{ISSUE}")

#: Long text with words of many lengths, none longer than the narrow room.
LONG_TEXT = " ".join(["the", "delivery", "waited", "on", "an", "unusually-long-hyphenated-word", "while"] * 6)
LONG_DETAIL = f"why: {LONG_TEXT}"

#: The outcome payload that makes a multi-word event carry each of its words.
OUTCOMES: dict[str, dict[str, object]] = {
    "CHECKS FAILED": {"outcome": "failed"},
    "PARTIAL": {"outcome": "partial"},
    "FAILED": {"outcome": "failed"},
    "stopped": {"outcome": "stopped"},
    "turned down": {"decision": "turned_down"},
    "accepted": {"decision": "accepted"},
}

#: Fields the record never holds as null.
_NEVER_NULL: dict[str, object] = {"used": {}, "detail": {}}

#: The events the page cuts rather than wraps: a title (LOG-R15).
CUT_EVENTS = frozenset({"delivery.picked"})

READ_AT = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


def _names(event_type: str, key: str) -> list[str]:
    """One list of names the catalogue gives an event: its words or its fields."""
    return list(cast("list[str]", EVENT_CATALOGUE[event_type][key]))


def _cases() -> list[tuple[str, str]]:
    """Every catalogue event with each of its words."""
    return [(event, word) for event in EVENT_CATALOGUE for word in _names(event, "words")]


def _payload(event_type: str, word: str) -> dict[str, object]:
    """The event's required fields, null where null is allowed, with the word's outcome."""
    fields = [*_names(event_type, "required_payload"), *_conditional(event_type, word)]
    payload: dict[str, object] = {name: _NEVER_NULL.get(name) for name in fields}
    payload.update(OUTCOMES.get(word, {}))
    return payload


def _conditional(event_type: str, word: str) -> list[str]:
    """The fields the catalogue requires only for this word's outcome."""
    by_word = cast("dict[str, list[str]]", EVENT_CATALOGUE[event_type]["conditional_payload"])
    return list(by_word.get(word, []))


def _claimed(event_type: str, word: str) -> tuple[str, ...]:
    """The fields the record must name as claimed: the event's own and its outcome's."""
    return (*CLAIMED_FIELDS.get(event_type, ()), *_conditional(event_type, word))


def _event_lines(event_type: str, word: str, *, narrow: bool, text: str = LONG_TEXT) -> list[str]:
    """The lines one event draws on a page, without the opening and day lines."""
    record = make_record(
        event_type,
        "example/shop",
        _payload(event_type, word),
        issue=ISSUE,
        source="engine" if event_type in ENGINE_SOURCED else "dev-org",
        claimed=_claimed(event_type, word),
        occurred_at="2026-12-02T08:00:00Z",
        text=text,
        details=(LONG_DETAIL,),
    )
    page = render([record], LogView(project="example/shop", read_at=READ_AT, narrow=narrow))
    day = next(index for index, line in enumerate(page) if line.startswith("-- "))
    return page[day + 1 :]


def _text_column(word: str) -> int:
    """Where the text starts: after the word, and never before column 31's place."""
    word_column = TIME_WIDTH + len(GAP) + ISSUE_WIDTH + len(GAP)
    return word_column + max(WORD_WIDTH, len(word)) + len(GAP)


@pytest.mark.parametrize(("event_type", "word"), _cases())
def test_every_event_starts_one_line_of_four_columns_at_80(event_type: str, word: str) -> None:
    """Time, issue, word and text stand two spaces apart, within 80 columns.

    The text opens on a word as long as the room a 13-column word leaves,
    so a wider word that does not give way runs past column 80.
    """
    word_column = TIME_WIDTH + len(GAP) + ISSUE_WIDTH + len(GAP)
    full = "x" * (80 - _text_column(""))
    first = _event_lines(event_type, word, narrow=False, text=f"{full} {LONG_TEXT}")[0]
    text_column = _text_column(word)
    assert len(first) <= 80, first
    assert first[TIME_WIDTH:word_column] == f"{GAP}#{ISSUE}{GAP}", first
    assert first[word_column:].startswith(word), first
    assert first[text_column - len(GAP) : text_column] == GAP, first
    assert first[text_column] != " ", first


@pytest.mark.parametrize(("event_type", "word"), _cases())
def test_every_event_fits_40_columns_in_the_narrow_form(event_type: str, word: str) -> None:
    """Every line of the narrow form is at most 40 columns, the first line holding the word."""
    lines = _event_lines(event_type, word, narrow=True)
    assert lines[0].split(GAP)[-1].strip() == word, lines[0]
    assert all(len(line) <= 40 for line in lines), lines


def _contents(lines: list[str], text_column: int) -> str:
    """The text on an event's lines, read back as one run of words."""
    return " ".join([lines[0][text_column:], *(line.strip() for line in lines[1:])])


#: The two forms of the page.
FORMS = ["standard", "narrow"]


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize(("event_type", "word"), [c for c in _cases() if c[0] not in CUT_EVENTS])
def test_every_event_keeps_all_its_text_wrapped_and_never_cut(event_type: str, word: str, form: str) -> None:
    """The text and the detail line wrap onto the next lines, and every word is there."""
    narrow = form == "narrow"
    lines = _event_lines(event_type, word, narrow=narrow)
    if narrow:
        lines = ["", *lines[1:]]
    shown = _contents(lines, 0 if narrow else _text_column(word)).strip()
    assert shown.startswith(LONG_TEXT), lines
    assert LONG_DETAIL in shown, lines
    assert "…" not in shown, lines


@pytest.mark.parametrize("form", FORMS)
def test_a_title_too_long_for_its_form_is_cut_after_a_whole_word(form: str) -> None:
    """The one text LOG-R15 cuts, a title, ends in an ellipsis after a whole word."""
    narrow = form == "narrow"
    lines = _event_lines("delivery.picked", "picked", narrow=narrow)
    title = lines[1].strip() if narrow else lines[0][_text_column("picked") :]
    assert title.endswith("…"), lines
    assert LONG_TEXT.startswith(title.removesuffix("…")), lines
    assert LONG_TEXT[len(title) - 1] == " ", lines
