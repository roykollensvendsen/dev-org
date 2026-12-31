"""The spoken words of an open stall in the needs answer (BOX-R4, BOX-R5, issue #4814).

The status view words a stall in ``dev_org.core.views.needs``; the voice may
not import the core, so the same words live here too, and
``src/dev_org/voice/tests/test_stall_needs_you.py`` holds the two copies equal.
"""

from __future__ import annotations

from typing import Any

from dev_org.voice.say.common import without_questions


def stall_need_line(stall: dict[str, Any]) -> str:
    """One open stall: its subject, rule and age, in the status view's words.

    The core hands each stall's rule in plain words as ``why`` (issue #5549).
    """
    why = stall.get("why") or f"stalled: {stall['rule']}"
    return f"{stall['subject']}  {why}, {stall['age_minutes']} min"


def stall_count_words(count: int) -> str:
    """How many open stalls wait on the owner, in the status view's words."""
    return "1 stall waits on you" if count == 1 else f"{count} stalls wait on you"


def stall_sentences(stalls: list[dict[str, Any]]) -> list[str]:
    """The stalls of a needs answer: the count first, then one sentence each."""
    if not stalls:
        return []
    count = stall_count_words(len(stalls))
    lines = (without_questions(stall_need_line(s)) for s in stalls)
    return [f"{count[0].upper()}{count[1:]}.", *(f"{line}." for line in lines)]
