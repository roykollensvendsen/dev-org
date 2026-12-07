"""Build the sentence a voice tool is read aloud from, and nothing else.

Every ``say`` is built here from the fields of its own answer: the same
record in gives the same words out, and no other text is read aloud. The
rules are VOICE-R3 to VOICE-R15: one line, at most 400 characters with
any ``Simulated: `` prefix, a first sentence that stands alone, a fixed
order with what needs the operator counted first and named last, one
unit of time rounded down, an issue spoken with its short name, a pull
request spoken as "its pull request", and only the marks the ear can
take outside double quotes.

This module knows no records and no clock of its own. It reads the
answer it is handed, so every sentence can be rebuilt from its fields.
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


def quote_text(text: str) -> str:
    """Worker words quoted as data (VOICE-R14): cleaned, cut at 160 characters."""
    cleaned = text.replace("\r", " ").replace("\n", " ").replace('"', "'").strip()
    if len(cleaned) <= MAX_QUOTED:
        return f'"{cleaned}"'
    cut = cleaned.rfind(" ", 0, MAX_QUOTED)
    kept = cleaned[:cut] if cut > 0 else cleaned[:MAX_QUOTED]
    return f'"{kept}" The rest is cut.'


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
        return f"issue {issue}, {cut_at_word(title, MAX_SHORT_NAME)}"
    return f"issue {issue}"


def _capitalised(text: str) -> str:
    """A phrase at the start of a sentence, with its first letter capitalised."""
    return text[:1].upper() + text[1:] if text else text


def _again_phrase(issue: object) -> str:
    """The same issue again in one ``say``: its number alone (VOICE-R8)."""
    number = issue.get("issue") if isinstance(issue, dict) else issue
    return f"issue {number}"


def _clean_spoken(text: str) -> str:
    """Fixture words made safe to say: one line, only the allowed marks."""
    cleaned = " ".join(text.replace('"', "'").split())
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
            if (
                not quoted
                and index > 0
                and text[index - 1] in ".?"
                and (index + 1 == len(text) or text[index + 1] == " ")
            ):
                sentences.append(text[start : index + 1].strip())
                start = index + 1
            continue
        if char in ".?" and not quoted and (index + 1 == len(text) or text[index + 1] == " "):
            sentences.append(text[start : index + 1].strip())
            start = index + 1
    tail = text[start:].strip()
    if tail:
        sentences.append(tail)
    return sentences


def check_say(say: str) -> list[str]:
    """What is wrong with a ``say``, in the words of the rules it breaks.

    An empty list is a ``say`` the ear can take: one line, within its
    limits with any prefix, only the allowed marks outside quotes, no
    clock time, and at most one question, last.
    """
    problems: list[str] = []
    if "\n" in say or "\r" in say:
        problems.append("more than one line")
    if len(say) > MAX_TOTAL:
        problems.append("over 400 characters")
    sentences = split_sentences(say)
    if sentences and len(sentences[0]) > MAX_FIRST_SAY:
        problems.append("first sentence over 119 characters")
    outside = outside_quotes(say)
    if any(not (char.isalnum() or char in _ALLOWED_PUNCT) for char in outside):
        problems.append("a mark outside quotes that VOICE-R10 does not allow")
    if _CLOCK.search(outside):
        problems.append("a clock time")
    questions = [text for text in sentences if "?" in outside_quotes(text)]
    if len(questions) > 1:
        problems.append("more than one question")
    elif questions and questions[0] is not sentences[-1]:
        problems.append("a question that is not last")
    return problems


# --------------------------------------------------------------------------
# Lost sources (VOICE-R13, VOICE-R29, VOICE-R35)
# --------------------------------------------------------------------------


def _lost_details(data: dict[str, Any]) -> list[dict[str, Any]]:
    """The sources this answer could not read, as their fields hold them."""
    lost = data.get("unreachable")
    if isinstance(lost, list) and lost:
        return [item for item in lost if isinstance(item, dict)]
    return []


def _lost_sentence(lost: dict[str, Any], now: datetime) -> str:
    """One lost source named with its age, in the words of VOICE-R13."""
    source = str(lost.get("source") or "log")
    display = {"log": "dev-org's log", "board": "the board", "engine": "the engine"}.get(source, source)
    why = _clean_spoken(str(lost.get("why_spoken") or "it cannot be read"))
    seconds = _seconds_between(now, parse_time(lost.get("since")))
    age = f" for {duration_words(seconds)}" if seconds is not None else ""
    return f"I cannot read {display}: {why}{age}."


def _board_marks_sentence(data: dict[str, Any], opts: _Opts) -> str:
    """What the board still marks, when the log is the lost source."""
    count = data.get("needs_you_count")
    items = data.get("needs_items") or []
    names = [issue_phrase(item) for item in items[: opts.max_needs]]
    if count is None:
        return "I do not know how many things need you."
    noun = "thing" if count == 1 else "things"
    verb = "needs" if count == 1 else "need"
    if not names:
        return f"The board marks at least {count} {noun} that {verb} you."
    return f"The board marks at least {count} {noun} that {verb} you: {_join(names, final=', and ')}."


def _lost_opening(data: dict[str, Any], now: datetime, unknown: str) -> str:
    """The opening of an answer with a lost source: named, aged, then unknown."""
    lost = _lost_details(data)
    if not lost:
        return unknown
    return f"{_lost_sentence(lost[0], now)} {unknown}"


def _status_needs(data: dict[str, Any], opts: _Opts) -> str:
    """The needs of a status answer, named last (VOICE-R5)."""
    entries = data.get("needs_you", {}).get("issues", []) if isinstance(data.get("needs_you"), dict) else []
    phrases: list[str] = []
    loop_phrase = ""
    for entry in entries[: opts.max_needs]:
        if entry.get("issue") is None:
            asks = entry.get("needs", {}).get("asks") or "add credit, then start it"
            loop_phrase = f"the loop: {_clean_spoken(str(asks))}"
        else:
            phrases.append(
                f"{issue_phrase(entry)}, {_status_kind_phrase(entry.get('needs', {}).get('kind'))}"
            )
    if loop_phrase:
        phrases.append(loop_phrase)
    if not phrases:
        return ""
    if loop_phrase and len(phrases) > 1:
        text = "; ".join(phrases[:-1]) + f"; and {phrases[-1]}"
    else:
        text = "; ".join(phrases)
    remaining = len(entries) - opts.max_needs
    if remaining > 0:
        text += f", and {remaining} more"
    return f"Needs you: {text}."


def _status_kind_phrase(kind: str | None) -> str:
    """One needs-you item in a status answer, by its kind."""
    return {
        "split": "is partial and must be split",
        "question": "has a question",
        "approval": "waits for an approval",
        "stopped": "is stopped and waits for you",
    }.get(str(kind), "needs you")


def _running_clause(issue: dict[str, Any], now: datetime) -> str:
    """One running delivery as a status answer names it."""
    phrase = issue_phrase(issue)
    if issue.get("state") == "quiet":
        quiet_for = _for(now, issue.get("seen_at"))
        running_for = _for(now, issue.get("since"))
        return f"{phrase}, no sign of life for {quiet_for}, running for {running_for}"
    clause = phrase
    if issue.get("since") is not None:
        clause += f", for {_for(now, issue.get('since'))}"
    if issue.get("seen_at") is not None:
        clause += f", last seen {_ago(now, issue.get('seen_at'))}"
    elif issue.get("since") is not None:
        clause += ", with no sign of life yet"
    return clause


def _status_counts(data: dict[str, Any]) -> list[str]:
    """The counts of what is not running, in a fixed order (VOICE-R5)."""
    counts: list[str] = []
    checking = data.get("checking", {}).get("count") if isinstance(data.get("checking"), dict) else None
    following = data.get("next", {}) if isinstance(data.get("next"), dict) else {}
    if checking:
        counts.append(_is_are(checking, "checking"))
    if following.get("ready"):
        counts.append(_is_are(following["ready"], "ready"))
    waiting = sum(
        1
        for item in following.get("issues", [])
        if item.get("state") == "waiting" and item.get("waiting_reason") != "loop"
    )
    if waiting:
        counts.append(_is_are(waiting, "waiting"))
    elif not following.get("issues") and following.get("waiting"):
        counts.append(_is_are(following["waiting"], "waiting"))
    failed = sum(1 for item in following.get("issues", []) if item.get("state") == "failed")
    if failed:
        counts.append(f"{failed} {'has' if failed == 1 else 'have'} failed")
    return counts


def _status_first_sentences(
    loop: dict[str, Any], needs: str, running_count: object, now: datetime
) -> list[str]:
    """The loop and its needs count, as the opening sentences of a status."""
    state = loop.get("state")
    if state == "stopped":
        asked = _ago(now, loop.get("since"))
        return [
            f"The loop is stopped, as you asked {asked}, and {needs}.",
            "Nothing new starts and nothing merges.",
        ]
    if state == "paused":
        prefix = _clean_spoken(str(loop.get("cause_spoken") or "The loop is paused"))
        detail = _clean_spoken(str(loop.get("cause_detail") or ""))
        when = f" {_ago(now, loop.get('since'))}" if loop.get("since") else ""
        cause = f"{prefix}{when}: {detail}." if detail else f"{prefix}{when}."
        paused = f"The loop is paused with {_delivery_words(running_count)}, and {needs}."
        return [paused, cause]
    if state == "running":
        return [f"The loop is running with {_delivery_words(running_count)}, and {needs}."]
    return [f"I do not know whether the loop is running, and {needs}."]


def _status_say(data: dict[str, Any], ctx: dict[str, Any], opts: _Opts) -> str:
    """The overview: loop and count first, what runs, counts, unknown, needs last."""
    now: datetime = ctx["now"]
    loop = data.get("loop") or {}
    state = loop.get("state")
    if state == "lost":
        return _status_lost_loop_say(data, now, opts)
    lost = _lost_details(data)
    if lost and lost[0].get("source") == "log":
        return _status_log_down_say(data, now, opts)
    running = data.get("running", {}) if isinstance(data.get("running"), dict) else {}
    sentences = _status_first_sentences(
        loop, needs_words(data.get("needs_you_count")), running.get("count"), now
    )
    sentences.extend(_status_running_sentences(data, now, state))
    if not opts.drop_counts:
        counts = _status_counts(data)
        if counts and state == "paused":
            sentences.append(f"Of the rest, {_join(counts)}.")
        elif counts:
            sentences.append(f"Not running: {_join(counts)}.")
    sentences.extend(_status_unknown_sentences(data, now))
    if data.get("open_count") == 0:
        sentences.extend(
            [
                "No issue is ready, so nothing can start.",
                "Nothing has happened yet in this project.",
            ]
        )
    needs_sentence = _status_needs(data, opts)
    if needs_sentence:
        sentences.append(needs_sentence)
    return " ".join(sentences)


def _status_running_sentences(data: dict[str, Any], now: datetime, state: object) -> list[str]:
    """What runs (or waits for a paused loop), before the counts of the rest."""
    running = data.get("running", {}).get("issues", []) if isinstance(data.get("running"), dict) else []
    if running:
        prefix = "Running after the stop" if state == "stopped" else "Running"
        clauses = [_running_clause(issue, now) for issue in running]
        return [f"{prefix}: {'; '.join(clauses)}."]
    waiting = data.get("waiting_for_loop") or []
    if waiting:
        return [f"{_capitalised(issue_phrase(issue))}, is waiting: for the loop." for issue in waiting]
    return []


def _status_unknown_sentences(data: dict[str, Any], now: datetime) -> list[str]:
    """What a lost or stale source leaves unknown, named with its age."""
    sentences: list[str] = []
    lost_sentences = [
        sentence
        for lost in _lost_details(data)
        if lost.get("source") != "log"
        for sentence in (_lost_sentence(lost, now), "So I do not know what the other sources show.")
    ]
    sentences.extend(lost_sentences)
    sources = data.get("sources") or {}
    if isinstance(sources, dict):
        for name, display in (("board", "The board"), ("log", "The log"), ("engine", "The engine")):
            source = sources.get(name) or {}
            if source.get("state") == "stale" and source.get("read_at"):
                sentences.append(f"{display} was last read {_ago(now, source.get('read_at'))}.")
    return sentences


def _status_lost_loop_say(data: dict[str, Any], now: datetime, opts: _Opts) -> str:
    """The lost-loop opening of VOICE-R35, then what ran, then the needs."""
    loop = data.get("loop") or {}
    sentences = [
        "The loop is not running.",
        f"It ended {_ago(now, loop.get('at') or loop.get('since'))} without being stopped.",
        "You can start it again by voice.",
        _needs_phrase(data.get("needs_you_count")),
    ]
    sentences.extend(
        f"{_capitalised(issue_phrase(issue))}, was running when the loop ended; "
        "I do not know how it stands now."
        for issue in (data.get("was_running") or [])[: opts.max_needs]
    )
    needs_sentence = _status_needs(data, opts)
    if needs_sentence:
        sentences.append(needs_sentence)
    return " ".join(sentences)


def _status_log_down_say(data: dict[str, Any], now: datetime, opts: _Opts) -> str:
    """The log cannot be read (VOICE-E18): named, aged, then what still shows."""
    lost = _lost_details(data)[0]
    sentences = [_lost_sentence(lost, now), "So I do not know what else has happened."]
    sentences.extend(
        f"The engine still shows {issue_phrase(issue)}, {issue.get('state')}; "
        "I do not know when it last moved."
        for issue in (data.get("running", {}).get("issues") or [])[: opts.max_needs]
    )
    sentences.append("At a terminal: dev-org doctor.")
    sentences.append(_board_marks_sentence(data, opts))
    return " ".join(sentences)


def _whats_new_say(data: dict[str, Any], ctx: dict[str, Any], opts: _Opts) -> str:
    """What is new since this client last asked, needs still last (VOICE-R24)."""
    now: datetime = ctx["now"]
    if _lost_details(data):
        opening = _lost_opening(data, now, "So I do not know what is new.")
        return f"{opening} {_board_marks_sentence(data, opts)}" if data.get("needs_you_count") else opening
    count = data.get("count") or 0
    needs_count = data.get("needs_you_count")
    if count == 0:
        if needs_count:
            noun = "thing" if needs_count == 1 else "things"
            verb = "needs" if needs_count == 1 else "need"
            still = f"{needs_count} {noun} still {verb} you"
        else:
            still = "nothing needs you"
        first = f"Nothing is new since you last asked, {_ago_from(now, data.get('since'))}, and {still}."
        loop_sentence = _loop_sentence(data.get("loop") or {}, now, data.get("running_count"))
        return f"{first} {loop_sentence}"
    sentences = [
        (
            f"Since you last asked, {_ago_from(now, data.get('since'))}, "
            f"{count} {'thing is' if count == 1 else 'things are'} new, and {needs_words(needs_count)}."
        )
    ]
    labels = {
        "done": "Done",
        "opened": "Pull request opened",
        "started": "Started",
        "failed": "Failed",
        "retried": "Retried",
        "needs_you": "Needs you",
    }
    items = data.get("items") or []
    short_names = data.get("short_names") or {}
    titles = data.get("titles") or {}
    for item in items[: opts.max_needs]:
        number = item.get("issue")
        phrase = issue_phrase(number, short_names.get(str(number)), title=titles.get(str(number)))
        sentences.append(f"{labels.get(item.get('group'), 'New')}: {phrase}. ")
    if len(items) > opts.max_needs:
        sentences.append(f"And {len(items) - opts.max_needs} more are new.")
    new_needs = {item.get("issue") for item in items if item.get("group") == "needs_you"}
    needs_items = data.get("needs_items") or []
    if needs_items:
        names = [issue_phrase(item) for item in needs_items]
        before = ", as before" if not (new_needs & {item.get("issue") for item in needs_items}) else ""
        sentences.append(f"Still waiting on you{before}: {_join(names, final=', and ')}.")
    return " ".join(sentence.strip() for sentence in sentences)


def _kind_noun(kind: str | None, count: int = 1) -> str:
    """A needs kind as a noun phrase: ``1 split``, ``2 questions``."""
    words = {"split": "split", "question": "question", "approval": "approval", "stopped": "stopped thing"}
    word = words.get(str(kind), "thing")
    if kind == "stopped":
        word = "stopped thing" if count == 1 else "stopped things"
        return f"{count} {word}"
    return f"{count} {word if count == 1 else word + 's'}"


def _split_item_sentences(
    item: dict[str, Any], phrase: str, now: datetime, opts: _Opts, *, with_issue: bool
) -> list[str]:
    """A split item: partial, its criteria when asked by number, then the terminal."""
    del opts
    since = (item.get("needs") or {}).get("since") or item.get("since")
    sentences = [f"{phrase}, is partial and must be split."]
    if with_issue and item.get("criteria_met") is not None:
        sentences.append(
            f"It ran out of time {_ago(now, since)} with {item.get('criteria_met')} of "
            f"{item.get('criteria_total')} acceptance criteria met."
        )
        sentences.append("Approving a split is not done by voice.")
    terminal = _terminal_sentence(item)
    if terminal:
        sentences.append(terminal)
    return sentences


def _question_item_sentences(
    item: dict[str, Any], phrase: str, now: datetime, opts: _Opts, *, with_issue: bool
) -> list[str]:
    """A question item: what was asked, its words quoted, and how to answer."""
    needs = item.get("needs") or {}
    since = needs.get("since") or item.get("since")
    asks = str(needs.get("asks") or "")
    if with_issue:
        sentences = [f"{phrase}, asked {_ago(now, since)}."]
        if not opts.drop_quotes:
            sentences.append(quote_text(asks))
    elif opts.drop_quotes:
        sentences = [f"{phrase}, asked {_ago(now, since)}."]
    else:
        sentences = [f"{phrase}, asked {_ago(now, since)}: {quote_text(asks)}"]
    sentences.append("You can answer by voice.")
    return sentences


def _approval_item_sentences(
    item: dict[str, Any], phrase: str, now: datetime, opts: _Opts, *, with_issue: bool
) -> list[str]:
    """An approval item: what waits, then the command to type."""
    del now, opts, with_issue
    sentences = [f"{phrase}, waits for your approval."]
    terminal = _terminal_sentence(item)
    if terminal:
        sentences.append(terminal)
    return sentences


def _stopped_item_sentences(
    item: dict[str, Any], phrase: str, now: datetime, opts: _Opts, *, with_issue: bool
) -> list[str]:
    """A stopped item: its cause, then the command to type."""
    del now, opts, with_issue
    asks = _clean_spoken(str((item.get("needs") or {}).get("asks") or ""))
    head = f"{phrase}, is stopped and needs you: {asks}." if asks else f"{phrase}, is stopped and needs you."
    sentences = [head]
    terminal = _terminal_sentence(item)
    if terminal:
        sentences.append(terminal)
    return sentences


def _plain_item_sentences(
    item: dict[str, Any], phrase: str, now: datetime, opts: _Opts, *, with_issue: bool
) -> list[str]:
    """Any other item: that it needs the operator, then its command."""
    del now, opts, with_issue
    sentences = [f"{phrase}, needs you."]
    terminal = _terminal_sentence(item)
    if terminal:
        sentences.append(terminal)
    return sentences


def _needs_item_sentences(item: dict[str, Any], now: datetime, opts: _Opts, *, with_issue: bool) -> list[str]:
    """One needs-you item in a ``devorg_needs_me`` answer (VOICE-R15)."""
    needs = item.get("needs") or {}
    if item.get("issue") is None:
        asks = _clean_spoken(str(needs.get("asks") or item.get("asks") or ""))
        return [f"The loop is stopped: {asks}.", "At a terminal: dev-org start."]
    builders = {
        "split": _split_item_sentences,
        "question": _question_item_sentences,
        "approval": _approval_item_sentences,
        "stopped": _stopped_item_sentences,
    }
    kind = str(needs.get("kind") or item.get("kind") or "")
    builder = builders.get(kind, _plain_item_sentences)
    return builder(item, _capitalised(issue_phrase(item)), now, opts, with_issue=with_issue)


def _terminal_sentence(item: dict[str, Any]) -> str:
    """The command that answers one item, as one spoken sentence."""
    needs = item.get("needs") or {}
    read_first = needs.get("read_first") or item.get("read_first")
    answer_with = needs.get("answer_with") or item.get("answer_with")
    if read_first and answer_with:
        return f"At a terminal: {read_first}, then {answer_with}."
    if answer_with and "<" not in answer_with:
        return f"At a terminal: {answer_with}."
    if read_first:
        return f"At a terminal: {read_first}."
    return ""


def _needs_me_say(data: dict[str, Any], ctx: dict[str, Any], opts: _Opts) -> str:
    """What waits on the operator, counted and kinded, oldest first (VOICE-R15)."""
    now: datetime = ctx["now"]
    if data.get("issue") is not None:
        return _needs_me_one_say(data, now, opts)
    if _lost_details(data):
        opening = _lost_opening(data, now, "So I do not know what waits on you.")
        return f"{opening} {_board_marks_sentence(data, opts)}"
    items = data.get("items") or []
    if not items:
        return "Nothing needs you."
    kinds: list[tuple[Any, int]] = []
    for item in items:
        kind = (item.get("needs") or {}).get("kind") or item.get("kind")
        for index, (known, amount) in enumerate(kinds):
            if known == kind:
                kinds[index] = (known, amount + 1)
                break
        else:
            kinds.append((kind, 1))
    count = data.get("count") or len(items)
    noun = "thing" if count == 1 else "things"
    verb = "needs" if count == 1 else "need"
    kind_turns = [_kind_noun(kind, amount) for kind, amount in kinds]
    sentences = [f"{count} {noun} {verb} you: {_join(kind_turns)}."]
    for item in items[: opts.max_needs]:
        sentences.extend(_needs_item_sentences(item, now, opts, with_issue=False))
    if len(items) > opts.max_needs:
        sentences.append(f"And {len(items) - opts.max_needs} more need you.")
    return " ".join(sentences)


def _needs_me_one_say(data: dict[str, Any], now: datetime, opts: _Opts) -> str:
    """One issue asked about by number (VOICE-R15, VOICE-R21)."""
    number = data.get("issue")
    if not data.get("exists"):
        return _no_such_issue_say(number, data)
    items = data.get("items") or []
    if not items:
        issue = data.get("issue_object") or {}
        clause = _nothing_clause(issue, now)
        terminal = _nothing_terminal(issue)
        return f"{_capitalised(issue_phrase(issue))}, does not need you: {clause}. {terminal}".strip()
    return " ".join(_needs_item_sentences(items[0], now, opts, with_issue=True))


def _nothing_clause(issue: dict[str, Any], now: datetime) -> str:
    """How an issue that needs nothing stands, after ``does not need you``."""
    state = issue.get("state")
    clause = f"it is {state}"
    if state == "running":
        clause = f"it is running, attempt {issue.get('attempt')}, for {_for(now, issue.get('since'))}"
    elif state == "quiet":
        clause = f"it is quiet, no sign of life for {_for(now, issue.get('seen_at'))}"
    elif state == "checking":
        waited = _for(now, _pr_opened(issue))
        clause = f"it is checking, its pull request has waited {waited} for checks"
    elif state == "done":
        clause = "it is done"
    elif state == "ready":
        clause = "it is ready"
    elif state == "waiting":
        clause = _waiting_clause(issue)
    elif state == "failed":
        clause = f"it failed {_ago(now, issue.get('since'))}: its checks did not pass"
    return clause


def _nothing_terminal(issue: dict[str, Any]) -> str:
    """The commands to type for an issue that needs nothing (VOICE-R21)."""
    number = issue.get("issue")
    if issue.get("state") in ("running", "quiet"):
        return f"At a terminal: dev-org show {number}, or dev-org stop {number} to stop it."
    return f"At a terminal: dev-org show {number}."


def _no_such_issue_say(number: object, data: dict[str, Any]) -> str:
    """No such issue, with what stands instead (VOICE-E17)."""
    ready = data.get("ready_issue")
    if ready:
        return f"There is no issue {number} in this project. {_capitalised(issue_phrase(ready))} is ready."
    return f"There is no issue {number} in this project. No issue is ready yet."


def _pr_detail(issue: dict[str, Any]) -> dict[str, Any]:
    """The pull request detail of an issue object, when it carries one."""
    detail = issue.get("pr_detail") or issue.get("pr")
    return detail if isinstance(detail, dict) else {}


def _pr_opened(issue: dict[str, Any]) -> object:
    """When an issue's pull request opened, from its fields."""
    return _pr_detail(issue).get("opened_at")


def _waiting_clause(issue: dict[str, Any]) -> str:
    """What a waiting issue waits for, in a clause."""
    waits = issue.get("waits_details") or []
    if waits:
        return f"it is waiting for {issue_phrase(waits[0])} to merge"
    if issue.get("waiting_reason") == "loop":
        return "it is waiting for the loop"
    if issue.get("waiting_reason") == "to_be_marked_ready":
        return "it is waiting to be marked ready"
    return "it is waiting"


def _done_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A done delivery at the head of its answer."""
    merged = _pr_detail(issue).get("merged_at") or issue.get("since")
    return [f"{phrase}, is done: merged {_ago(now, merged)}."]


def _checking_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A checking delivery at the head of its answer."""
    waited = _for(now, _pr_opened(issue))
    return [f"{phrase}, is checking: its pull request has waited {waited} for checks."]


def _running_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A running delivery at the head of its answer."""
    return [f"{phrase}, is running: attempt {issue.get('attempt')}, for {_for(now, issue.get('since'))}."]


def _quiet_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A quiet delivery at the head of its answer."""
    return [f"{phrase}, is quiet: no sign of life for {_for(now, issue.get('seen_at'))}."]


def _waiting_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A waiting delivery at the head of its answer."""
    del now
    return [f"{phrase}, is waiting: {_waiting_tail(issue)}."]


def _needs_you_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A needs-you delivery at the head of its answer."""
    needs = issue.get("needs") or {}
    when = needs.get("since") or issue.get("since")
    return [f"{phrase}, needs you: it asked a question {_ago(now, when)}."]


def _partial_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A partial delivery at the head of its answer."""
    return [f"{phrase}, is partial: it ran out of time {_ago(now, issue.get('since'))} and must be split."]


def _ready_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A ready delivery at the head of its answer."""
    del now
    tail = "it is next to be picked" if issue.get("is_pick") else "it waits for its turn"
    return [f"{phrase}, is ready: {tail}."]


def _failed_first(issue: dict[str, Any], now: datetime, phrase: str) -> list[str]:
    """A failed delivery at the head of its answer."""
    follows = (issue.get("attempt") or 1) + 1
    return [
        f"{phrase}, failed {_ago(now, issue.get('since'))}: its checks did not pass.",
        f"Attempt {follows} follows, {issue.get('failed_attempts')} of 3 failed.",
    ]


def _delivery_first_sentences(issue: dict[str, Any], now: datetime) -> list[str]:
    """The first sentence of a delivery answer, for every state (VOICE-E12)."""
    phrase = _capitalised(issue_phrase(issue))
    builders = {
        "done": _done_first,
        "checking": _checking_first,
        "running": _running_first,
        "quiet": _quiet_first,
        "waiting": _waiting_first,
        "needs you": _needs_you_first,
        "partial": _partial_first,
        "ready": _ready_first,
        "failed": _failed_first,
    }
    builder = builders.get(str(issue.get("state")))
    if builder is None:
        return [f"{phrase}, is {issue.get('state')}."]
    return builder(issue, now, phrase)


def _waiting_tail(issue: dict[str, Any]) -> str:
    """What a waiting delivery waits for, after ``is waiting``."""
    waits = issue.get("waits_details") or []
    if waits:
        return f"for {issue_phrase(waits[0])}, to merge"
    if issue.get("waiting_reason") == "loop":
        return "for the loop"
    if issue.get("waiting_reason") == "to_be_marked_ready":
        return "to be marked ready"
    return "for its turn"


def _commit_clause(commits: dict[str, Any], now: datetime) -> str:
    """The commits on a branch, as one checked clause."""
    count = commits.get("count")
    if count:
        noun = "commit" if count == 1 else "commits"
        verb = "is" if count == 1 else "are"
        return f"{count} {noun} {verb} on its branch, from {_ago(now, commits.get('newest_at'))}"
    return "no commit is on its branch yet" if count == 0 and commits else ""


def _checks_clause(issue: dict[str, Any], checks: dict[str, Any]) -> str:
    """The checks that have run, as one checked clause."""
    if checks.get("pr") == "waiting":
        return "its pull request waits for checks"
    if checks.get("pr") == "passed":
        return "its pull request passed its checks"
    if not checks.get("run") and issue.get("pr") is None and not _pr_detail(issue):
        return "no checks have run"
    if checks.get("local") == "passed":
        return "its local checks passed"
    if checks.get("local") == "failed":
        return "its local checks failed"
    return ""


def _pr_clause(issue: dict[str, Any], now: datetime, rows: dict[str, Any], *, skip_pr: bool) -> str:
    """The pull request itself, as one checked clause."""
    if skip_pr:
        return ""
    pr = _pr_detail(issue)
    if not pr:
        return "there is no pull request yet" if rows.get("checks") is not None else ""
    if pr.get("state") == "open":
        return "its pull request is open"
    if pr.get("state") == "draft":
        return "its pull request is a draft"
    if pr.get("state") == "merged":
        return f"its pull request merged {_ago(now, pr.get('merged_at'))}"
    return ""


def _checked_sentence(issue: dict[str, Any], now: datetime, *, skip_pr: bool = False) -> str:
    """What dev-org checked on a branch, separate from what was seen (VOICE-R11)."""
    rows = issue.get("rows") or {}
    clauses = [
        clause
        for clause in (
            _commit_clause(rows.get("commits") or {}, now),
            _checks_clause(issue, rows.get("checks") or {}),
            _pr_clause(issue, now, rows, skip_pr=skip_pr),
        )
        if clause
    ]
    if not clauses:
        return ""
    if len(clauses) == 1:
        return f"Checked: {clauses[0]}."
    return f"Checked: {'; '.join(clauses[:-1])}, and {clauses[-1]}."


def _delivery_say(data: dict[str, Any], ctx: dict[str, Any], opts: _Opts) -> str:
    """One delivery: its state first, then seen against checked (VOICE-R11)."""
    now: datetime = ctx["now"]
    if not data.get("exists"):
        return _no_such_issue_say(data.get("issue"), data)
    issue = data.get("issue_object") or {}
    if _lost_details(data):
        return _lost_opening(data, now, f"So I do not know how {issue_phrase(issue)} stands.")
    sentences = _delivery_first_sentences(issue, now)
    rows = issue.get("rows") or {}
    latest = rows.get("latest") or {}
    if issue.get("state") in ("running", "quiet"):
        spoken = _clean_spoken(str(latest.get("spoken") or ""))
        if latest.get("at") and spoken:
            sentences.append(f"Seen: {spoken} {_ago(now, latest.get('at'))}.")
        else:
            sentences.append("Seen: there is no sign of life yet.")
    state = issue.get("state")
    checked = (
        _checked_sentence(issue, now, skip_pr=state in ("checking", "done"))
        if issue.get("attempt") is not None
        else ""
    )
    if checked:
        sentences.append(checked)
    sentences.extend(_delivery_needs_sentences(issue, opts))
    return " ".join(sentences)


def _delivery_needs_sentences(issue: dict[str, Any], opts: _Opts) -> list[str]:
    """How a delivery's need, if any, is answered, last."""
    needs = issue.get("needs") or {}
    kind = needs.get("kind")
    if kind == "question":
        sentences: list[str] = []
        if not opts.drop_quotes:
            sentences.append(quote_text(str(needs.get("asks") or "")))
        sentences.append("You can answer by voice.")
        return sentences
    if kind in ("split", "approval", "stopped"):
        item = {"needs": needs, "issue": issue.get("issue")}
        terminal = _terminal_sentence(item)
        return [terminal] if terminal else []
    return ["It does not need you."]


def _next_count_phrases(data: dict[str, Any]) -> list[str]:
    """The other open issues counted once each, by their state (VOICE-E6)."""
    counts = data.get("counts") or {}
    phrases: list[str] = []
    for key, word in (
        ("running", "running"),
        ("checking", "checking"),
        ("ready", "ready"),
        ("waiting", "waiting"),
    ):
        amount = counts.get(key)
        if amount:
            phrases.append(_is_are(amount, word))
    if counts.get("failed"):
        amount = counts["failed"]
        phrases.append(f"{amount} {'has' if amount == 1 else 'have'} failed")
    if counts.get("needs_you"):
        amount = counts["needs_you"]
        phrases.append(f"{amount} {'needs' if amount == 1 else 'need'} you")
    return phrases


def _next_say(data: dict[str, Any], ctx: dict[str, Any], opts: _Opts) -> str:
    """What is next and why, then the rest counted (VOICE-E6)."""
    now: datetime = ctx["now"]
    del opts
    if _lost_details(data):
        return _lost_opening(data, now, "So I do not know what is next.")
    pick = data.get("pick_issue")
    if not pick:
        return "Nothing is next: no issue is ready. An issue must be marked ready on the board first."
    sentences = [f"Next is {issue_phrase(pick)}."]
    why_kind = data.get("why_kind")
    if why_kind == "only_ready":
        sentences.append("Why: it is the only ready issue.")
    elif why_kind == "highest_priority":
        sentences.append(f"Why: it has the highest priority of {data.get('ready_count')} ready issues.")
    elif why_kind == "lowest_number":
        priority = pick.get("priority")
        band = f" with priority {priority}" if priority is not None else ""
        sentences.append(f"Why: it is the lowest number of {data.get('tied_count')} ready issues{band}.")
    loop_state = (data.get("loop") or {}).get("state")
    if loop_state == "stopped":
        sentences.append("The loop is stopped, so nothing will be picked until it starts again.")
    elif loop_state == "paused":
        sentences.append("The loop is paused, so nothing will be picked while it is paused.")
    elif loop_state == "lost":
        sentences.append("The loop is not running, so nothing will be picked until it starts again.")
    phrases = _next_count_phrases(data)
    if phrases:
        sentences.append(f"Of the other open issues, {_join(phrases)}.")
    return " ".join(sentences)


def _recap_display_phrase(detail: dict[str, Any]) -> str:
    """One worked-on issue counted in a recap, by state and kind."""
    state = detail.get("state")
    kind = (detail.get("needs") or {}).get("kind")
    if state == "needs you" and kind == "question":
        return "asked a question"
    if state == "needs you":
        return "is stopped"
    if state == "partial":
        return "is partial"
    if state == "failed":
        return "has failed"
    if state == "quiet":
        return "is quiet"
    return f"is {state}"


def _count_phrase(amount: int, phrase: str) -> str:
    """``1 is done`` or ``2 are done`` for a recap count."""
    if phrase.startswith(("asked", "has")):
        verb_phrase = phrase
        return (
            f"{amount} {verb_phrase}" if amount == 1 else f"{amount} {verb_phrase.replace('has', 'have', 1)}"
        )
    word = phrase.removeprefix("is ")
    return _is_are(amount, word)


def _recap_needs_sentence(data: dict[str, Any], opts: _Opts) -> str:
    """The needs of a recap, named last with their kind (VOICE-E7)."""
    items = data.get("needs_items") or []
    if not items:
        return ""
    articles = {"split": "a split", "question": "a question", "approval": "an approval", "stopped": "stopped"}
    phrases = []
    for item in items[: opts.max_needs]:
        kind = item.get("kind")
        phrases.append(f"{issue_phrase(item)}, {articles.get(kind, 'a thing')}")
    text = "; ".join(phrases)
    if len(items) > opts.max_needs:
        text += f", and {len(items) - opts.max_needs} more"
    return f"Needs you: {text}."


def _recap_first_sentences(data: dict[str, Any], now: datetime, details: list[dict[str, Any]]) -> list[str]:
    """The first sentences of a recap: the period, its count and its needs."""
    period = data.get("period") or "today"
    count = len(details)
    needs_count = data.get("needs_you_count")
    needs = needs_words(needs_count) + " now" if needs_count else "nothing needs you"
    noun = "issue" if count == 1 else "issues"
    if period == "night" and count == 0:
        return [
            f"Last night dev-org did nothing, and {needs}.",
            "The loop was not running, and the log holds nothing from those hours.",
        ]
    if period == "today" and count == 0:
        loop_words = _loop_state_words(data.get("loop") or {}, now)
        ready_tail = ", and no issue is ready" if data.get("ready_count") == 0 else ""
        return [f"Today dev-org has worked on no issue, and {needs}.", f"{loop_words}{ready_tail}."]
    lead = {"night": "Last night", "yesterday": "Yesterday"}.get(str(period), "Today")
    return (
        [f"{lead} dev-org worked on {count} {noun}, and {needs}."]
        if period != "today"
        else [f"Today dev-org has worked on {count} {noun}, and {needs}."]
    )


def _recap_follow_sentences(data: dict[str, Any], details: list[dict[str, Any]]) -> list[str]:
    """The counts, done and failed of a recap that worked on something."""
    if not details:
        return []
    grouped: list[tuple[str, int]] = []
    for detail in details:
        phrase = _recap_display_phrase(detail)
        for index, (known, amount) in enumerate(grouped):
            if known == phrase:
                grouped[index] = (known, amount + 1)
                break
        else:
            grouped.append((phrase, 1))
    phrases = [_count_phrase(amount, phrase) for phrase, amount in grouped]
    sentences = [f"Of the {len(details)}: {_join(phrases)}."]
    done = data.get("done_details") or []
    if done:
        sentences.append(f"Done: {_join([issue_phrase(item) for item in done])}.")
    failed = data.get("failed") or []
    if failed:
        names = [issue_phrase(number, (data.get("short_names") or {}).get(str(number))) for number in failed]
        sentences.append(f"Failed: {_join(names)}.")
    else:
        sentences.append("Nothing failed.")
    return sentences


def _recap_say(data: dict[str, Any], ctx: dict[str, Any], opts: _Opts) -> str:
    """A day, a night or yesterday: what was worked on, then the needs (VOICE-E7)."""
    now: datetime = ctx["now"]
    if _lost_details(data):
        return _lost_opening(data, now, "So I do not know what happened.")
    details = data.get("worked_on_details") or []
    sentences = _recap_first_sentences(data, now, details)
    sentences.extend(_recap_follow_sentences(data, details))
    needs_sentence = _recap_needs_sentence(data, opts)
    if needs_sentence:
        sentences.append(needs_sentence)
    return " ".join(sentences)


def _steer_phrase(data: dict[str, Any]) -> str:
    """One issue as the steer fields name it, or its number alone."""
    issue = data.get("issue_object")
    if isinstance(issue, dict) and issue.get("issue") is not None:
        return _capitalised(issue_phrase(issue))
    return _capitalised(issue_phrase(data.get("issue")))


def _steer_running_phrases(data: dict[str, Any]) -> list[str]:
    """The running issues a refusal names, each by number and short name."""
    return [issue_phrase(item) for item in (data.get("running") or []) if isinstance(item, dict)]


def _steer_runs_on(data: dict[str, Any]) -> str:
    """What runs on, for a loop that is stopped or stopping (VOICE-E15)."""
    running = [item for item in (data.get("running") or []) if isinstance(item, dict)]
    if not running:
        return ""
    if len(running) == 1:
        return (
            f"{_capitalised(issue_phrase(running[0]))}, runs on after the stop, until its pull request opens."
        )
    names = [_again_phrase(item) for item in running]
    return (
        f"{_join(names, final=' and ').capitalize()}, run on after the stop, until their pull requests open."
    )


def _steer_step1_say(  # noqa: C901, PLR0911, PLR0912, PLR0915 - one read-back per steer action
    answer: dict[str, Any], data: dict[str, Any], now: datetime
) -> str:
    """The read-back before a spoken yes (VOICE-R16, VOICE-E5, E8, E15, E20)."""
    action = data.get("action")
    if action == "answer":
        issue = data.get("issue_object") or {}
        phrase = _steer_phrase(data)
        waited = _for(now, data.get("question_since") or issue.get("needs_since"))
        first = f"{phrase}, has waited {waited} for your answer."
        asked = str(data.get("question") or "")
        said = f"You said: {quote_text(str(data.get('text') or ''))}"
        closing = f"Do you want me to send that answer to issue {data.get('issue')}?"
        full = (
            f"{first} It asked: {quote_text(asked)} {said} {closing}"
            if asked
            else f"{first} {said} {closing}"
        )
        limit = MAX_SAY if answer.get("simulated") else MAX_TOTAL
        if len(full) <= limit:
            return full
        return f"{first} {said} {closing}"
    if action == "say":
        issue = data.get("issue_object") or {}
        phrase = _steer_phrase(data)
        if issue.get("seen_at"):
            state = (
                f"{phrase}, is running: attempt {issue.get('attempt')}, "
                f"last seen {_ago(now, issue.get('seen_at'))}."
            )
        elif issue.get("state") == "quiet":
            state = f"{phrase}, is quiet: no sign of life for {_for(now, issue.get('seen_at'))}."
        else:
            state = f"{phrase}, is running: attempt {issue.get('attempt')}, with no sign of life yet."
        said = f"You said: {quote_text(str(data.get('text') or ''))}"
        return f"{state} {said} Do you want me to send those words to issue {data.get('issue')}?"
    loop = data.get("loop") or {}
    if action == "stop":
        running = data.get("running") or []
        if running:
            names = _join([issue_phrase(item) for item in running if isinstance(item, dict)])
            noun = "delivery" if len(running) == 1 else "deliveries"
            first = f"The loop is running {len(running)} {noun}: {names}"
        else:
            first = "The loop is running with no delivery"
        checking = data.get("checking_count") or 0
        if checking:
            noun = "pull request" if checking == 1 else "pull requests"
            verb = "waits" if checking == 1 else "wait"
            first += f", and {checking} {noun} {verb} for checks"
        first += "."
        if running:
            on = _steer_runs_on(data)
            goes_on = _lower_first(on.removesuffix("runs on after the stop, until its pull request opens."))
            second_body = (
                f"{goes_on}goes on until its pull request opens, nothing new starts, and nothing merges."
            )
            if len(running) > 1:
                names = _join(
                    [_again_phrase(item) for item in running if isinstance(item, dict)], final=" and "
                )
                second_body = (
                    f"{names} go on until their pull requests open, nothing new starts, and nothing merges."
                )
            second = f"If I stop the loop, {second_body}"
        else:
            second = "If I stop the loop, nothing new starts, and nothing merges."
        return f"{first} {second} Do you want me to stop the loop?"
    loop_state = loop.get("state")
    ready = data.get("ready_issues") or []
    pick = data.get("pick")
    if ready and isinstance(pick, dict):
        noun = "issue" if len(ready) == 1 else "issues"
        ready_say = f"{len(ready)} {noun} is ready: {issue_phrase(pick)}." if len(ready) == 1 else ""
        if len(ready) > 1:
            ready_say = f"Next is {issue_phrase(pick)} of {len(ready)} ready issues."
    else:
        ready_say = "No issue is ready."
    if loop_state == "paused":
        cause = _clean_spoken(str(loop.get("cause_spoken") or "The loop is paused"))
        detail = _clean_spoken(str(loop.get("cause_detail") or ""))
        when = _ago(now, loop.get("since"))
        cause_say = f"{cause} {when}: {detail}." if detail else f"{cause} {when}."
        return f"The loop is paused. {cause_say} {ready_say} Do you want me to start the loop?"
    if loop_state == "lost":
        ended = _ago(now, loop.get("at") or loop.get("since"))
        opening = f"The loop is not running. It ended {ended} without being stopped."
        return f"{opening} {ready_say} Do you want me to start the loop?"
    opening = f"The loop is stopped: you stopped it {_ago(now, loop.get('since'))}."
    return f"{opening} {ready_say} Do you want me to start the loop?"


def _steer_step2_say(data: dict[str, Any], now: datetime) -> str:  # noqa: PLR0911 - one say per action
    """What a yes carried out, as dev-org saw it (VOICE-R19, VOICE-E5, E8, E15)."""
    del now
    action = data.get("action")
    seen = bool(data.get("seen"))
    phrase = _steer_phrase(data)
    if action == "answer":
        plain = issue_phrase(data.get("issue_object") or data.get("issue"))
        if not seen:
            return f"Your answer is on its way to {plain}. I have not seen it arrive yet."
        state_after = str(data.get("state_after") or "ready")
        tail = ", and next to be picked" if data.get("is_pick") else ""
        first = (
            f"Your answer is sent to {_lower_first(phrase)}. "
            f"It no longer needs you: it is {state_after}{tail}."
        )
        return f"{first} {_steer_needs_tail(data)}"
    if action == "say":
        plain = issue_phrase(data.get("issue_object") or data.get("issue"))
        if not seen:
            return f"Your words are on their way to {plain}. I have not seen them arrive yet."
        tail = "It does not need you." if not data.get("issue_needs") else "It still needs you."
        return f"Your words reached {plain}: its session has them. {tail}"
    if action == "stop":
        if not seen:
            return "The loop is stopping. I have not seen it stop yet."
        runs_on = _steer_runs_on(data)
        return (
            "The loop is stopped, as you asked: nothing new starts and nothing merges."
            + (f" {runs_on}" if runs_on else "")
        ).strip()
    if not seen:
        return "The loop is starting. I have not seen it start yet."
    pick = data.get("pick")
    if isinstance(pick, dict) and pick.get("issue") is not None:
        return (
            "The loop is running again. It looks at the board every minute, "
            f"and {issue_phrase(pick)}, is next."
        )
    return "The loop is running again. It looks at the board every minute, and no issue is ready."


def _lower_first(text: str) -> str:
    """A capitalised phrase lowered again, mid-sentence."""
    return text[:1].lower() + text[1:] if text else text


def _steer_needs_tail(data: dict[str, Any]) -> str:
    """What still needs the operator after an answer (VOICE-E5)."""
    count = data.get("needs_you_count")
    if not count:
        return "Nothing needs you."
    noun = "thing" if count == 1 else "things"
    verb = "needs" if count == 1 else "need"
    first = data.get("first_need")
    if isinstance(first, dict) and first.get("issue") is not None:
        kind = _status_kind_phrase(first.get("kind"))
        return f"{count} {noun} still {verb} you: {issue_phrase(first)}, {kind}."
    return f"{count} {noun} still {verb} you."


def _steer_terminal(data: dict[str, Any]) -> str:
    """The command to type instead, for a yes the bridge cannot take."""
    action = data.get("action")
    if action == "start":
        return "dev-org start"
    if action == "stop":
        return "dev-org stop"
    quoted = quote_text(str(data.get("text") or ""))
    if action == "say":
        return f"dev-org say {data.get('issue')} {quoted}"
    return f"dev-org answer {data.get('issue')} {quoted}"


def _steer_refusal_say(  # noqa: C901, PLR0911, PLR0912, PLR0915 - one branch per refusal row
    answer: dict[str, Any], data: dict[str, Any], now: datetime
) -> str:
    """Every refusal row, with the one step that would fit (VOICE-R33)."""
    del now
    reason = answer.get("reason")
    tool = str(answer.get("tool") or "")
    action = data.get("action")
    phrase = _steer_phrase(data)
    plain = _lower_first(phrase)
    if reason == "code_expired":
        return (
            "That yes came too late: the question ran out after 2 minutes. Nothing was changed. Ask me again."
        )
    if reason == "code_unknown":
        return "I have no open question for that yes. Nothing was done. Tell me again what you want done."
    if reason == "code_used":
        return "That was already done. Nothing was done twice."
    if reason == "no_token":
        return (
            "dev-org does not accept this phone now. Nothing was read. "
            "At a terminal on the hub: dev-org login voice."
        )
    if reason == "not_voice":
        terminal = _steer_terminal(data)
        ending = terminal if terminal.endswith('"') else f"{terminal}."
        return (
            f"The voice bridge cannot take a yes for dev-org yet. Nothing was sent. At a terminal: {ending}"
        )
    if reason == "decide_class":
        answer_with = _clean_spoken(str((data.get("issue_object") or {}).get("needs_answer_with") or ""))
        terminal = f"At a terminal: {answer_with}." if answer_with else "At a terminal: dev-org approve."
        return (
            f"{phrase}, waits for an approval, not an answer. Approving is not done by voice. "
            f"Nothing was sent. {terminal}"
        )
    if reason == "text_empty":
        if action == "answer":
            return "I got no answer to send. Nothing was sent. Say the answer again."
        return "I got no words to send. Nothing was sent. Say the words again."
    if reason == "text_too_long":
        return (
            "That is too long to read back to you. Nothing was sent. "
            "Say it in one or two sentences, or let me pass it to dev-org's lead."
        )
    if reason == "bad_input":
        if tool == "devorg_loop":
            return "I can only start or stop the loop. Nothing was done."
        candidates = data.get("candidates") or []
        if candidates:
            names = [issue_phrase(item) if isinstance(item, dict) else str(item) for item in candidates]
            asked = _join(names, final=", or ")
            return f"I got no issue number I can use. Nothing was sent. Which issue do you mean: {asked}?"
        return "That is not an issue number I can use. Nothing was sent. Say the issue number again."
    if reason == "no_such_issue":
        number = data.get("issue")
        if action == "answer":
            waiting = data.get("question_waiting")
            if isinstance(waiting, dict):
                return (
                    f"There is no issue {number} in this project. Nothing was sent. "
                    f"A question waits on {issue_phrase(waiting)}."
                )
            return f"There is no issue {number} in this project. Nothing was sent. No question is waiting."
        running = _steer_running_phrases(data)
        if running:
            return (
                f"There is no issue {number} in this project. Nothing was sent. "
                f"Running now: {_join(running)}."
            )
        return f"There is no issue {number} in this project. Nothing was sent. No delivery is running."
    if reason == "no_question":
        waiting = data.get("question_waiting")
        if isinstance(waiting, dict):
            return (
                f"{phrase}, has no question waiting. Nothing was sent. "
                f"A question waits on {issue_phrase(waiting)}."
            )
        return f"{phrase}, has no question waiting. Nothing was sent. No question is waiting."
    if reason == "not_running":
        issue = data.get("issue_object") or {}
        if issue.get("needs_kind") == "question":
            clause = "It needs you: it asked a question."
        elif issue.get("needs_kind") == "split":
            clause = "It needs you: it is partial and must be split."
        else:
            clause = f"It is {issue.get('state')}."
        running = _steer_running_phrases(data)
        tail = f"Running now: {_join(running)}." if running else "No delivery is running."
        return f"Nothing is running on {plain}, so nobody would hear that. {clause} Nothing was sent. {tail}"
    if reason == "changed":
        state_after = str(
            data.get("state_after") or (data.get("issue_object") or {}).get("state") or "changed"
        )
        if action == "answer":
            return (
                f"{phrase}, no longer waits for an answer: it is {state_after} now. "
                "Your answer was not sent. Tell me again what you want done."
            )
        if action == "say":
            return (
                f"{phrase}, is no longer running: it is {state_after} now. "
                "Your words were not sent. If they still matter, let me pass them to dev-org's lead."
            )
        return f"{phrase}, has changed. Nothing was done. Tell me again what you want done."
    if reason == "log" or reason in ("board", "engine"):
        display = {"log": "dev-org's log", "board": "the board", "engine": "the engine"}.get(
            str(reason), str(reason)
        )
        return (
            f"I cannot read {display}, so I will not send anything now. "
            f"Nothing was sent. Ask me again when the {reason} is back."
        )
    return _failure_say(answer)


def _steer_answer_say(answer: dict[str, Any]) -> str:  # noqa: PLR0911 - one say per steer outcome
    """The say of a steer answer, from its fields alone (VOICE-R16 to R36)."""
    now = parse_time(answer.get("read_at")) or datetime.now().astimezone(UTC)
    data = answer.get("data")
    if not isinstance(data, dict):
        if answer.get("reason") == "no_token":
            return _steer_refusal_say(answer, {}, now)
        return _failure_say(answer)
    outcome = answer.get("outcome")
    if outcome == "needs_yes":
        return _steer_step1_say(answer, data, now)
    if outcome in ("ok", "sent") and data.get("event"):
        return _steer_step2_say(data, now)
    if outcome == "nothing" and answer.get("reason") is None and data.get("action") in ("start", "stop"):
        loop = data.get("loop") or {}
        if data.get("action") == "start":
            return "The loop is already running. Nothing was changed."
        if loop.get("state") == "lost":
            return (
                f"The loop is not running. It ended {_ago(now, loop.get('at') or loop.get('since'))} "
                "without being stopped. Nothing was changed."
            )
        runs_on = _steer_runs_on(data)
        return f"The loop is already stopped. {runs_on} Nothing was changed.".replace("  ", " ")
    return _steer_refusal_say(answer, data, now)


def _steer_say(answer: dict[str, Any]) -> str:
    """A steer tool that is declared but not built (the refusal table)."""
    tool = answer.get("tool")
    data = answer.get("data") or {}
    action = data.get("action")
    if tool == "devorg_answer":
        return "Answering a question by voice is not built yet. Nothing was sent."
    if tool == "devorg_say":
        return "Sending words to a running delivery by voice is not built yet. Nothing was sent."
    if action == "stop":
        return "Stopping the loop by voice is not built yet. Nothing was done. At a terminal: dev-org stop."
    return "Starting the loop by voice is not built yet. Nothing was done. At a terminal: dev-org start."


def _bad_input_say(answer: dict[str, Any]) -> str:
    """A call made wrongly, with the step that would fit."""
    tool = answer.get("tool")
    if tool == "devorg_recap":
        return "I can recap today, last night, or yesterday. Nothing was read."
    return "That is not an issue number I can use. Nothing was read."


def build_say(answer: dict[str, Any]) -> str:
    """The ``say`` of one whole answer, built again from its fields (VOICE-R3).

    The answer is the object a voice tool returns, without its ``say``
    (or with it; it is rebuilt either way). Simulate mode puts its
    prefix in front, and the result fits its limits with that prefix.
    """
    simulated = bool(answer.get("simulated"))
    ctx: dict[str, Any] = {
        "now": parse_time(answer.get("read_at")) or datetime.now().astimezone(),
        "sources": answer.get("sources") or {},
    }
    data = answer.get("data")
    if answer.get("reason") == "timeout":
        say = _failure_say(answer)
        return f"{SIMULATED_PREFIX}{say}" if simulated else say
    if (
        str(answer.get("tool")) in ("devorg_answer", "devorg_say", "devorg_loop")
        or answer.get("reason") == "no_token"
    ):
        say = _steer_answer_say(answer)
        return f"{SIMULATED_PREFIX}{say}" if simulated else say
    if not isinstance(data, dict):
        say = _failure_say(answer)
        return f"{SIMULATED_PREFIX}{say}" if simulated else say
    builders = {
        "devorg_status": _status_say,
        "devorg_whats_new": _whats_new_say,
        "devorg_needs_me": _needs_me_say,
        "devorg_delivery": _delivery_say,
        "devorg_next": _next_say,
        "devorg_recap": _recap_say,
    }
    builder = builders.get(str(answer.get("tool")))
    if builder is None or answer.get("outcome") in ("not_built", "bad_input"):
        say = _failure_say(answer)
        return f"{SIMULATED_PREFIX}{say}" if simulated else say
    attempts = [
        _Opts(),
        _Opts(drop_counts=True),
        _Opts(drop_counts=True, drop_quotes=True),
        _Opts(drop_counts=True, drop_quotes=True, max_needs=2),
        _Opts(drop_counts=True, drop_quotes=True, max_needs=1),
    ]
    best = ""
    for opts in attempts:
        say = builder(data, ctx, opts)
        candidate = f"{SIMULATED_PREFIX}{say}" if simulated else say
        if len(candidate) <= MAX_TOTAL and (not check_say(candidate) or _first_fits(candidate)):
            return candidate
        if not best or len(candidate) < len(best):
            best = candidate
    return best


def _first_fits(say: str) -> bool:
    """Whether the first sentence alone fits, whatever else is wrong."""
    sentences = split_sentences(say)
    return bool(sentences) and len(sentences[0]) <= MAX_FIRST_SAY


def _failure_say(answer: dict[str, Any]) -> str:
    """The ``say`` of an answer that is not a look result."""
    reason = answer.get("reason")
    outcome = answer.get("outcome")
    if reason == "timeout":
        return (
            "dev-org did not answer in time, so I do not know its state. "
            "Nothing was changed. Ask me again in a minute."
        )
    if outcome == "not_built" or reason == "not_built":
        return _steer_say(answer)
    if reason == "no_token":
        return (
            "dev-org does not accept this phone now. Nothing was read. "
            "At a terminal on the hub: dev-org login voice."
        )
    if outcome == "bad_input":
        return _bad_input_say(answer)
    return "I do not know. Nothing was read."


__all__ = [
    "MAX_FIRST_SAY",
    "MAX_QUOTED",
    "MAX_SAY",
    "SIMULATED_PREFIX",
    "ago_words",
    "build_say",
    "check_say",
    "cut_at_word",
    "duration_words",
    "issue_phrase",
    "needs_words",
    "outside_quotes",
    "parse_time",
    "quote_text",
    "split_sentences",
]
