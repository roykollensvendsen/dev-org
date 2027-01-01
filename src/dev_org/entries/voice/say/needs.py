"""The spoken words of an open stall in the needs answer (BOX-R4, BOX-R5, issue #4814).

The status view words a stall in ``dev_org.core.observe.views.views.needs``; the voice may
not import the core, so the same words live here too, and
``src/dev_org/entries/voice/tests/test_stall_needs_you.py`` holds the two copies equal.
"""

from __future__ import annotations

from typing import Any, NamedTuple

from dev_org.entries.voice.say.common import without_questions


def stall_need_line(stall: dict[str, Any]) -> str:
    """One open stall: its subject, rule and age, in the status view's words.

    The core hands each stall's rule in plain words as ``why`` (issue #5549).
    """
    why = stall.get("why") or f"stalled: {stall['rule']}"
    return f"{stall['subject']}  {why}, {stall['age_minutes']} min"


def stall_count_words(count: int) -> str:
    """How many open stalls wait on the owner, in the status view's words."""
    return "1 stall waits on you" if count == 1 else f"{count} stalls wait on you"


class SpokenNeeds(NamedTuple):
    """The parts of a needs list as it is spoken, in this order (VOICE-R15)."""

    named: list[dict[str, Any]]
    more: int
    loop: list[dict[str, Any]]


def needs_spoken(items: list[dict[str, Any]], limit: int) -> SpokenNeeds:
    """The issues a needs answer names, how many it only counts, and a paused loop.

    The items come oldest first with a paused loop last. The cut at
    ``limit`` keeps the paused loop, since nothing else starts until it is
    answered, so it is named last, after the count of the rest.
    """
    issues = [item for item in items if item.get("issue") is not None]
    loop = [item for item in items if item.get("issue") is None]
    room = max(limit - len(loop), 0) if len(items) > limit else len(issues)
    return SpokenNeeds(issues[:room], len(issues) - room, loop)


def stall_sentences(stalls: list[dict[str, Any]]) -> list[str]:
    """The stalls of a needs answer: the count first, then one sentence each."""
    if not stalls:
        return []
    count = stall_count_words(len(stalls))
    lines = (without_questions(stall_need_line(s)) for s in stalls)
    return [f"{count[0].upper()}{count[1:]}.", *(f"{line}." for line in lines)]
