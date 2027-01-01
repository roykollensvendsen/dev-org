"""Every spoken look answer holds only the marks the ear can take (VOICE-R10).

Outside double quotes a ``say`` holds only letters, digits, spaces and
``. , : ; ' ? -``. A ``#``, a ``/`` or an arrow sounds wrong or is skipped
when the answer is read aloud. These play every look tool over the
reference story and each of its variants, and refuse a ``say`` with any
other mark outside quotes, naming the tool and the mark.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.entries.voice.say import outside_quotes
from dev_org.entries.voice.tests.test_voice_plain_english import VARIANTS, _look_says

if TYPE_CHECKING:
    import pathlib

#: The marks VOICE-R10 allows outside double quotes, besides letters and digits.
ALLOWED = frozenset(" .,:;'?-")


def disallowed_marks(say: str) -> list[str]:
    """The marks outside double quotes that VOICE-R10 does not allow, each once."""
    marks: list[str] = []
    for char in outside_quotes(say):
        if not char.isalnum() and char not in ALLOWED and char not in marks:
            marks.append(char)
    return marks


def test_a_mark_outside_quotes_is_named() -> None:
    """A ``#``, an arrow and a ``/`` outside quotes are each named once."""
    assert disallowed_marks("Issue #12 -> main/dev, #13 too.") == ["#", ">", "/"]


def test_marks_inside_quotes_are_left_out() -> None:
    """A title quoted as it is may hold any mark; the allowed marks pass outside."""
    assert disallowed_marks('It asked: "Use #12 or main/dev -> now?"') == []
    assert disallowed_marks("It is running, for 9 minutes; it's quiet - next?") == []


@pytest.mark.parametrize("variant", VARIANTS)
def test_every_look_say_holds_only_the_allowed_marks(tmp_path: pathlib.Path, variant: str | None) -> None:
    """No look answer over the story speaks a mark VOICE-R10 does not allow outside quotes."""
    says = _look_says(tmp_path, variant)
    broken = [f"{tool}: {mark!r} in {say!r}" for tool, say in says for mark in disallowed_marks(say)]
    assert not broken, f"variant {variant}: " + "; ".join(broken)
