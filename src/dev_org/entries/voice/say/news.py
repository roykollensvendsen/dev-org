"""The words of a news item that tells several needs at once (VOICE-R6, VOICE-R23).

When more than one need began between two looks, the one news item gives
their count first, then names at most three, then "and <n> more", and
holds no clock time (VOICE-R6, VOICE-R9). One need alone keeps the words
of :mod:`dev_org.entries.voice.news`.
"""

from __future__ import annotations

from typing import Any

from dev_org.entries.voice.say.common import _join, issue_phrase

#: How many needs a news item names before it only counts the rest (VOICE-R6).
MAX_NAMED = 3


def _need_name(item: dict[str, Any]) -> str:
    """One need as the list names it: an issue, or the paused loop."""
    if item.get("issue") is None:
        return "the paused loop"
    return issue_phrase(item)


def several_needs_sentences(items: list[dict[str, Any]]) -> tuple[str, ...]:
    """The count of the needs that began, then the list, then the way to hear them."""
    names = [_need_name(item) for item in items[:MAX_NAMED]]
    rest = len(items) - len(names)
    if rest:
        names.append(f"{rest} more")
    return (
        f"{len(items)} new things.",
        f"{_join(names, sep='; ', final='; and ')}.",
        "Ask what needs you to hear them.",
    )


__all__ = ["MAX_NAMED", "several_needs_sentences"]
