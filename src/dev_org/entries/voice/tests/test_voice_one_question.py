"""A spoken answer asks at most one question (VOICE-R7).

The owner listens while driving and can answer only one thing at a time.
These play every voice tool over the reference story and each of its
variants, look and steer alike, and count the question marks outside
double quotes in each ``say``. A quoted title may hold its own question
mark; it is the issue's words, not a question to the owner.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.entries.voice.say import outside_quotes
from dev_org.entries.voice.say.common import _clean_spoken, issue_phrase
from dev_org.entries.voice.say.needs import stall_sentences
from dev_org.entries.voice.tests.test_voice_plain_english import (
    LOOK_CALLS,
    STEER_CALLS,
    VARIANTS,
    _look_says,
    _steer_says,
)

if TYPE_CHECKING:
    import pathlib


def questions_asked(say: str) -> int:
    """How many question marks a ``say`` holds outside double quotes."""
    return outside_quotes(say).count("?")


def test_a_question_mark_inside_quotes_is_not_counted() -> None:
    """A quoted title's question mark is left out; the one asked outside counts."""
    assert questions_asked('Issue 13 asks: "Which branch? Main or dev?"') == 0
    assert questions_asked('Issue 13 asks: "Which branch?" Do you want to answer it?') == 1
    assert questions_asked("Is it running? Is it stuck?") == 2


def test_record_words_spoken_outside_quotes_never_ask() -> None:
    """A title, a record's reason and a stall line lose their own question marks."""
    stall = {"subject": "issue 12 why empty?", "why": "stalled: no answer?", "age_minutes": 5}
    spoken = [
        issue_phrase(12, title="Why is the cart empty?"),
        _clean_spoken("add credit? then start it?"),
        *stall_sentences([stall]),
    ]
    assert [questions_asked(text) for text in spoken] == [0, 0, 0, 0], spoken
    assert spoken[0] == "issue 12, Why is the cart empty"


@pytest.mark.parametrize("variant", VARIANTS)
def test_every_say_over_the_reference_story_asks_at_most_one_question(
    tmp_path: pathlib.Path, variant: str | None
) -> None:
    """No voice tool's say, in any variant, asks two questions; a failure names tool and say."""
    says = _look_says(tmp_path, variant) + _steer_says(tmp_path, variant)
    assert {tool for tool, _ in says} == {tool for tool, _ in LOOK_CALLS + STEER_CALLS}
    broken = [f"{tool}: {say}" for tool, say in says if questions_asked(say) > 1]
    assert broken == [], f"variant {variant}:\n" + "\n".join(broken)
