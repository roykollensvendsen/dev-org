"""The shared pieces of every spoken sentence: limits, times, names and the check.

One unit of time rounded down (VOICE-R9), an issue spoken with its short
name, worker words quoted and cut, and the check every ``say`` must pass
(VOICE-R3, VOICE-R4, VOICE-R7, VOICE-R10), and the short forms no
``say`` may use (VOICE-R25). The other modules of this
package build their sentences from these.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

#: The prefix simulate mode puts in front of every sentence.
SIMULATED_PREFIX = "Simulated: "
#: A ``say`` without the prefix holds at most this many characters.
MAX_SAY = 389
#: A first sentence with the prefix holds at most this many characters.
MAX_FIRST_SAY = 119
#: A first sentence without the prefix holds at most this many characters.
MAX_FIRST_ROOM = MAX_FIRST_SAY - len(SIMULATED_PREFIX)
#: Quoted text is cut at this many characters, inside the quotes.
MAX_QUOTED = 160
#: A short name is cut at a word to this many characters (VOICE-R8).
MAX_SHORT_NAME = 32
#: A ``say`` with any prefix holds at most this many characters.
MAX_TOTAL = 400
_MINUTE = 60
_HOUR = 60 * _MINUTE

#: The marks allowed outside double quotes (VOICE-R10), besides letters and digits.
_ALLOWED_PUNCT = frozenset(" .,:';?-")
_CLOCK = re.compile(r"\b\d{1,2}:\d{2}(:\d{2})?\b")

#: Short forms clear on a screen but hard to follow by ear (VOICE-R25).
#: A ``say`` spells each out in whole words, such as "pull request".
ABBREVIATIONS = frozenset(
    ("PR", "PRs", "CI", "WIP", "ETA", "e.g.", "i.e.", "etc.", "ASAP", "FYI", "TBD", "N/A"),
)
_ABBREVIATION = re.compile(
    r"(?<![\w.])("
    + "|".join(re.escape(word) for word in sorted(ABBREVIATIONS, key=len, reverse=True))
    + r")(?!\w)",
)


@dataclass(frozen=True)
class _Opts:
    """How much of a ``say`` to leave out when it would pass its limit."""

    drop_counts: bool = False
    drop_quotes: bool = False
    max_needs: int = 3


# --------------------------------------------------------------------------
# Times: one unit, rounded down, never a clock time (VOICE-R9)
# --------------------------------------------------------------------------


def duration_words(seconds: float) -> str:
    """One unit of time, rounded down: seconds, minutes, hours, then days."""
    whole = max(int(seconds), 0)
    if whole < 1:
        return "just now"
    if whole < _MINUTE:
        return _unit(whole, "second")
    if whole < _HOUR:
        return _unit(whole // 60, "minute")
    if whole < 48 * 3600:
        return _unit(whole // 3600, "hour")
    return _unit(whole // (24 * 3600), "day")


def ago_words(seconds: float) -> str:
    """An age in words: ``20 seconds ago``, or ``just now`` under one second."""
    words = duration_words(seconds)
    return words if words == "just now" else f"{words} ago"


def _unit(count: int, word: str) -> str:
    """``1 minute`` or ``9 minutes``."""
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def parse_time(value: object) -> datetime | None:
    """An ISO 8601 time in UTC, or None when the field holds no time."""
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.astimezone(UTC)


def _seconds_between(later: datetime | None, earlier: datetime | None) -> float | None:
    """The seconds from one field to another, or None when either is missing."""
    if later is None or earlier is None:
        return None
    return (later - earlier).total_seconds()


def _ago(now: datetime, value: object) -> str:
    """How long ago a field was, in the one unit VOICE-R9 allows."""
    seconds = _seconds_between(now, parse_time(value))
    return ago_words(seconds) if seconds is not None else "an unknown time ago"


def _for(now: datetime, value: object) -> str:
    """How long a field has lasted, in the one unit VOICE-R9 allows."""
    seconds = _seconds_between(now, parse_time(value))
    return duration_words(seconds) if seconds is not None else "an unknown time"


def _ago_from(now: datetime, start: object) -> str:
    """An age measured from the start field of a period (``since``)."""
    return _ago(now, start)


# --------------------------------------------------------------------------
# Quoting and naming
# --------------------------------------------------------------------------


def cut_at_word(text: str, limit: int) -> str:
    """Text cut at a whole word to at most ``limit`` characters."""
    cleaned = " ".join(text.split())
    if len(cleaned) <= limit:
        return cleaned
    head = cleaned[:limit]
    return head.rsplit(" ", 1)[0].rstrip(" ,;:") if " " in head else head


def first_or_split(whole: str, short: str, later: str) -> list[str]:
    """A first sentence whole when it fits, or a shorter one and the rest later (VOICE-R4).

    The room left for the simulate prefix is kept either way. Nothing is
    cut inside a word: what does not fit moves, whole, to the next sentence.
    """
    return [whole] if len(whole) <= MAX_FIRST_ROOM else [short, later]


def quote_text(text: str) -> str:
    """Worker words quoted as data (VOICE-R14): cleaned, cut at 160 characters."""
    cleaned = text.replace("\r", " ").replace("\n", " ").replace('"', "'").strip()
    if len(cleaned) <= MAX_QUOTED:
        return f'"{cleaned}"'
    cut = cleaned.rfind(" ", 0, MAX_QUOTED)
    kept = cleaned[:cut] if cut > 0 else cleaned[:MAX_QUOTED]
    return f'"{kept}" The rest is cut.'


def without_questions(text: str) -> str:
    """Record words to speak outside quotes, their own question marks taken out.

    Only the closing sentence of a ``say`` may ask the owner (VOICE-R7); a
    title or a reason spoken unquoted must not ask a second question.
    """
    return text.replace("?", "")


def issue_phrase(issue: object, short_name: str | None = None, *, title: str | None = None) -> str:
    """An issue as voice says it (VOICE-R8): number and short name, then number alone.

    With no short name the title is said, cut at a word to 32 characters.
    An issue object from a tool's fields may be handed in whole.
    """
    if isinstance(issue, dict):
        return issue_phrase(
            issue.get("issue"),
            issue.get("short_name") or short_name,
            title=issue.get("title") or title,
        )
    if short_name:
        return f"issue {issue}, {short_name}"
    if title:
        return f"issue {issue}, {cut_at_word(without_questions(title), MAX_SHORT_NAME)}"
    return f"issue {issue}"


def _capitalised(text: str) -> str:
    """A phrase at the start of a sentence, with its first letter capitalised."""
    return text[:1].upper() + text[1:] if text else text


def _again_phrase(issue: object) -> str:
    """The same issue again in one ``say``: its number alone (VOICE-R8)."""
    number = issue.get("issue") if isinstance(issue, dict) else issue
    return f"issue {number}"


#: The words after a dropped short name that close its appositive comma too.
_VERBS_AFTER_NAME = ("goes", "go", "is", "runs", "has", "does", "was")


def named_once(say: str, issues: list[dict[str, Any]]) -> str:
    """A ``say`` that keeps each issue's short name at its first naming only (VOICE-R8).

    Every later "issue 13, two-decimal prices" becomes "issue 13", so a
    builder may name an issue in full wherever it stands alone.
    """
    for issue in issues:
        say = _named_once_one(say, issue)
    return say


def _named_once_one(say: str, issue: dict[str, Any]) -> str:
    """One issue's later full namings cut to its number."""
    again = _again_phrase(issue)
    name = issue_phrase(issue).removeprefix(again)
    if not name:
        return say
    verbs = "|".join(_VERBS_AFTER_NAME)
    pattern = re.compile(rf"\b([Ii]{re.escape(again[1:])}){re.escape(name)}(?:,(?= (?:{verbs})\b))?")
    matches = list(pattern.finditer(say))
    for match in reversed(matches[1:]):
        say = say[: match.start()] + match.group(1) + say[match.end() :]
    return say


def issues_named_in(value: object) -> list[dict[str, Any]]:
    """Every issue record an answer's fields hold, with what names it."""
    if isinstance(value, list):
        return [issue for item in value for issue in issues_named_in(item)]
    if not isinstance(value, dict):
        return []
    found = [issue for item in value.values() for issue in issues_named_in(item)]
    if isinstance(value.get("issue"), int):
        found.append(value)
    return found + _issues_by_number(value)


def _issues_by_number(data: dict[str, Any]) -> list[dict[str, Any]]:
    """The issues an answer names through its ``short_names`` and ``titles`` maps."""
    short_names = _mapping(data.get("short_names"))
    titles = _mapping(data.get("titles"))
    numbers = {*short_names, *titles}
    return [
        {"issue": number, "short_name": short_names.get(number), "title": titles.get(number)}
        for number in numbers
    ]


def _mapping(value: object) -> dict[Any, Any]:
    """A field that should hold a mapping, or an empty one when it does not."""
    return value if isinstance(value, dict) else {}


def _clean_spoken(text: str) -> str:
    """Fixture words made safe to say: one line, only the allowed marks."""
    cleaned = without_questions(text.replace('"', "'"))
    return "".join(char if char.isalnum() or char in _ALLOWED_PUNCT else " " for char in cleaned).strip()


def _join(items: list[str], *, sep: str = ", ", final: str = " and ") -> str:
    """A list in one line: ``a``, ``a and b``, then ``a, b and c``."""
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return sep.join(items[:-1]) + final + items[-1]


def _is_are(count: int, word: str) -> str:
    """``1 is checking`` or ``2 are checking``."""
    return f"{count} {'is' if count == 1 else 'are'} {word}"


def needs_words(count: int | None) -> str:
    """The count of what needs the operator, in the words of the vocabulary."""
    if count is None:
        return "an unknown number of things need you"
    if count == 0:
        return "nothing needs you"
    if count == 1:
        return "1 thing needs you"
    return f"{count} things need you"


def _needs_phrase(count: int | None) -> str:
    """The needs count as a sentence of its own, capitalised."""
    words = needs_words(count)
    return words[0].upper() + words[1:] + "."


def _delivery_words(count: object) -> str:
    """How many deliveries run: ``no delivery``, ``1 delivery``, ``2 deliveries``."""
    if count is None:
        return "an unknown number of deliveries"
    if count == 0:
        return "no delivery"
    if count == 1:
        return "1 delivery"
    return f"{count} deliveries"


def _loop_state_words(loop: dict[str, Any], now: datetime) -> str:
    """The loop as a clause, without its delivery count."""
    state = loop.get("state")
    if state == "running":
        return "The loop is running"
    if state == "stopped":
        return f"The loop is stopped, as you asked {_ago(now, loop.get('since'))}"
    if state == "paused":
        return "The loop is paused"
    if state == "lost":
        return "The loop is not running"
    return "I do not know whether the loop is running"


def _loop_sentence(loop: dict[str, Any], now: datetime, count: int | None) -> str:
    """The loop as one sentence, for a nothing-new answer."""
    state = loop.get("state")
    if state == "running":
        return f"The loop is running with {_delivery_words(count)}."
    if state == "stopped":
        return f"The loop is stopped, as you asked {_ago(now, loop.get('since'))}."
    if state == "paused":
        return "The loop is paused."
    if state == "lost":
        return f"The loop is not running. It ended {_ago(now, loop.get('at') or loop.get('since'))}."
    return "I do not know whether the loop is running."


# --------------------------------------------------------------------------
# Checking a say (VOICE-R3, VOICE-R4, VOICE-R7, VOICE-R10)
# --------------------------------------------------------------------------


def outside_quotes(text: str) -> str:
    """The text outside double quotes, quoted spans taken out whole."""
    kept: list[str] = []
    quoted = False
    for char in text:
        if char == '"':
            quoted = not quoted
            kept.append(" ")
        elif not quoted:
            kept.append(char)
    return "".join(kept)


def split_sentences(text: str) -> list[str]:
    """The sentences of a ``say``, split outside quotes only."""
    sentences: list[str] = []
    start = 0
    quoted = False
    for index, char in enumerate(text):
        if char == '"':
            quoted = not quoted
        if _ends_sentence(text, index, quoted=quoted):
            sentences.append(text[start : index + 1].strip())
            start = index + 1
    tail = text[start:].strip()
    if tail:
        sentences.append(tail)
    return sentences


def _ends_sentence(text: str, index: int, *, quoted: bool) -> bool:
    """Whether a sentence ends at this character, outside quotes and before a space.

    A full stop or question mark ends one outside quotes; a closing quote
    ends one when the quoted words end with either mark.
    """
    if quoted or not (index + 1 == len(text) or text[index + 1] == " "):
        return False
    if text[index] == '"':
        return index > 0 and text[index - 1] in ".?"
    return text[index] in ".?"


def check_say(say: str) -> list[str]:
    """What is wrong with a ``say``, in the words of the rules it breaks.

    An empty list is a ``say`` the ear can take: one line, within its
    limits with any prefix, only the allowed marks outside quotes, no
    clock time, and at most one question, last.
    """
    sentences = split_sentences(say)
    return [
        *_length_problems(say, sentences),
        *_mark_problems(outside_quotes(say)),
        *_question_problems(sentences),
    ]


def abbreviations_in(say: str) -> list[str]:
    """The short forms of ``ABBREVIATIONS`` a ``say`` uses outside double quotes."""
    return _ABBREVIATION.findall(outside_quotes(say))


def _length_problems(say: str, sentences: list[str]) -> list[str]:
    """A ``say`` on more than one line, too long, or with a long first sentence."""
    problems: list[str] = []
    if "\n" in say or "\r" in say:
        problems.append("more than one line")
    if len(say) > MAX_TOTAL:
        problems.append("over 400 characters")
    if sentences and len(sentences[0]) > MAX_FIRST_SAY:
        problems.append("first sentence over 119 characters")
    return problems


def _mark_problems(outside: str) -> list[str]:
    """A mark the ear cannot take, or a clock time, in the text outside quotes."""
    problems: list[str] = []
    if any(not (char.isalnum() or char in _ALLOWED_PUNCT) for char in outside):
        problems.append("a mark outside quotes that VOICE-R10 does not allow")
    if _CLOCK.search(outside):
        problems.append("a clock time")
    return problems


def _question_problems(sentences: list[str]) -> list[str]:
    """More than one question, or one question that is not the last sentence."""
    questions = [text for text in sentences if "?" in outside_quotes(text)]
    if len(questions) > 1:
        return ["more than one question"]
    if questions and questions[0] is not sentences[-1]:
        return ["a question that is not last"]
    return []
