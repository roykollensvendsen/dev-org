"""The spoken sentences of status, news and what needs the operator.

The ``say`` of ``devorg_status``, ``devorg_whats_new`` and
``devorg_needs_me``, with the sentences for lost sources (VOICE-R13,
VOICE-R29, VOICE-R35) and how one issue stands when it needs nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.entries.voice.say.common import (
    _ago,
    _ago_from,
    _capitalised,
    _clean_spoken,
    _delivery_words,
    _for,
    _is_are,
    _join,
    _loop_sentence,
    _needs_phrase,
    _Opts,
    _seconds_between,
    duration_words,
    first_or_split,
    issue_phrase,
    needs_words,
    parse_time,
    quote_text,
)
from dev_org.entries.voice.say.needs import needs_spoken, stall_sentences

if TYPE_CHECKING:
    from datetime import datetime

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
    whole = f"I cannot read {display}: {why}{age}."
    return " ".join(first_or_split(whole, f"I cannot read {display}{age}.", f"{_capitalised(why)}."))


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
    checking = _dict_field(data, "checking").get("count")
    following = _dict_field(data, "next")
    counts = [
        _is_are(checking, "checking") if checking else "",
        _is_are(following["ready"], "ready") if following.get("ready") else "",
        _waiting_count(following),
        _failed_count(following),
    ]
    return [count for count in counts if count]


def _dict_field(data: dict[str, Any], key: str) -> dict[str, Any]:
    """One field of an answer when it is a mapping, else an empty one."""
    value = data.get(key)
    return value if isinstance(value, dict) else {}


def _waiting_count(following: dict[str, Any]) -> str:
    """How many wait for something other than the loop, as a count phrase."""
    issues = following.get("issues", [])
    waiting = sum(1 for item in issues if _waits_not_for_loop(item))
    if waiting:
        return _is_are(waiting, "waiting")
    if not issues and following.get("waiting"):
        return _is_are(following["waiting"], "waiting")
    return ""


def _waits_not_for_loop(item: dict[str, Any]) -> bool:
    """Whether a next issue waits, and for something other than the loop."""
    return item.get("state") == "waiting" and item.get("waiting_reason") != "loop"


def _failed_count(following: dict[str, Any]) -> str:
    """How many next issues failed, as a count phrase."""
    failed = sum(1 for item in following.get("issues", []) if item.get("state") == "failed")
    if not failed:
        return ""
    return f"{failed} {'has' if failed == 1 else 'have'} failed"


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
    """The overview in the order of VOICE-R5: answer, what runs, counts, unknown, needs last.

    A part with nothing to say gives no sentence; the parts left keep their order.
    """
    now: datetime = ctx["now"]
    loop = data.get("loop") or {}
    state = loop.get("state")
    if state == "lost":
        return _status_lost_loop_say(data, now, opts)
    lost = _lost_details(data)
    if lost and lost[0].get("source") == "log":
        return _status_log_down_say(data, now, opts)
    running = _dict_field(data, "running")
    sentences = _status_first_sentences(
        loop, needs_words(data.get("needs_you_count")), running.get("count"), now
    )
    sentences.extend(_status_running_sentences(data, now, state, opts))
    sentences.extend(_status_counts_sentences(data, opts, state))
    sentences.extend(_status_unknown_sentences(data, now))
    sentences.extend(_status_empty_sentences(data))
    sentences.append(_status_needs(data, opts))
    return " ".join(sentence for sentence in sentences if sentence)


def _status_counts_sentences(data: dict[str, Any], opts: _Opts, state: object) -> list[str]:
    """The counts of the rest as one sentence, unless the answer drops them."""
    if opts.drop_counts:
        return []
    counts = _status_counts(data)
    if not counts:
        return []
    if state == "paused":
        return [f"Of the rest, {_join(counts)}."]
    return [f"Not running: {_join(counts)}."]


def _status_empty_sentences(data: dict[str, Any]) -> list[str]:
    """What a project with no open issue says, before the needs."""
    if data.get("open_count") != 0:
        return []
    return [
        "No issue is ready, so nothing can start.",
        "Nothing has happened yet in this project.",
    ]


def _status_running_sentences(data: dict[str, Any], now: datetime, state: object, opts: _Opts) -> list[str]:
    """What runs (or waits for a paused loop), at most three named, before the counts of the rest."""
    running = data.get("running", {}).get("issues", []) if isinstance(data.get("running"), dict) else []
    if running:
        clauses = "; ".join(_running_clause(issue, now) for issue in running[: opts.max_needs])
        return [f"{_running_prefix(len(running), state)}: {clauses}{_more_tail(len(running), opts)}."]
    waiting = data.get("waiting_for_loop") or []
    if len(waiting) > 1:
        names = _join(_names(waiting[: opts.max_needs])) + _more_tail(len(waiting), opts)
        return [f"{len(waiting)} issues are waiting for the loop: {names}."]
    if waiting:
        return [f"{_capitalised(issue_phrase(waiting[0]))}, is waiting: for the loop."]
    return []


def _running_prefix(count: int, state: object) -> str:
    """What opens the running list; a count first where the opening gave none (VOICE-R6)."""
    if state == "stopped":
        return f"{count} deliveries run after the stop" if count > 1 else "Running after the stop"
    if state in ("running", "paused") or count == 1:
        return "Running"
    return f"{count} deliveries run"


def _names(issues: list[dict[str, Any]]) -> list[str]:
    """Each issue by its number and short name, in order."""
    return [issue_phrase(issue) for issue in issues]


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
    sentences.extend(_was_running_sentences(data.get("was_running") or [], opts))
    needs_sentence = _status_needs(data, opts)
    if needs_sentence:
        sentences.append(needs_sentence)
    return " ".join(sentences)


def _more_tail(count: int, opts: _Opts) -> str:
    """``, and 2 more`` when a list names fewer than it counts (VOICE-R6)."""
    return f", and {count - opts.max_needs} more" if count > opts.max_needs else ""


def _was_running_sentences(issues: list[dict[str, Any]], opts: _Opts) -> list[str]:
    """What ran when the loop ended: one named alone, more counted first (VOICE-R6)."""
    if len(issues) == 1:
        phrase = _capitalised(issue_phrase(issues[0]))
        return [f"{phrase}, was running when the loop ended; I do not know how it stands now."]
    if not issues:
        return []
    names = _join(_names(issues[: opts.max_needs])) + _more_tail(len(issues), opts)
    return [
        f"{len(issues)} issues were running when the loop ended: {names}.",
        "I do not know how they stand now.",
    ]


def _engine_shows_sentences(issues: list[dict[str, Any]], opts: _Opts) -> list[str]:
    """What the engine still shows: one named alone, more counted first (VOICE-R6)."""
    if len(issues) == 1:
        shows = f"{issue_phrase(issues[0])}, {issues[0].get('state')}"
        return [f"The engine still shows {shows}; I do not know when it last moved."]
    if not issues:
        return []
    shown = "; ".join(f"{issue_phrase(issue)}, {issue.get('state')}" for issue in issues[: opts.max_needs])
    return [
        f"The engine still shows {len(issues)} issues: {shown}{_more_tail(len(issues), opts)}.",
        "I do not know when they last moved.",
    ]


def _status_log_down_say(data: dict[str, Any], now: datetime, opts: _Opts) -> str:
    """The log cannot be read (VOICE-E18): named, aged, then what still shows."""
    lost = _lost_details(data)[0]
    sentences = [_lost_sentence(lost, now), "So I do not know what else has happened."]
    sentences.extend(_engine_shows_sentences(data.get("running", {}).get("issues") or [], opts))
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
    if count == 0:
        return _nothing_new_say(data, now)
    sentences = [
        (
            f"Since you last asked, {_ago_from(now, data.get('since'))}, "
            f"{count} {'thing is' if count == 1 else 'things are'} new, "
            f"and {needs_words(data.get('needs_you_count'))}."
        )
    ]
    items = data.get("items") or []
    sentences.extend(_new_item_sentences(data, items, opts))
    sentences.extend(_still_waiting_sentences(data, items, opts))
    return " ".join(sentence.strip() for sentence in sentences)


_NEW_LABELS = {
    "done": "Done",
    "opened": "Pull request opened",
    "started": "Started",
    "failed": "Failed",
    "retried": "Retried",
    "needs_you": "Needs you",
}


def _nothing_new_say(data: dict[str, Any], now: datetime) -> str:
    """Nothing is new: what still needs the operator, then the loop."""
    needs_count = data.get("needs_you_count")
    still = "nothing needs you"
    if needs_count:
        noun = "thing" if needs_count == 1 else "things"
        verb = "needs" if needs_count == 1 else "need"
        still = f"{needs_count} {noun} still {verb} you"
    first = f"Nothing is new since you last asked, {_ago_from(now, data.get('since'))}, and {still}."
    loop_sentence = _loop_sentence(data.get("loop") or {}, now, data.get("running_count"))
    return f"{first} {loop_sentence}"


def _new_item_sentences(data: dict[str, Any], items: list[dict[str, Any]], opts: _Opts) -> list[str]:
    """One sentence per new item up to the limit, then how many more."""
    short_names = data.get("short_names") or {}
    titles = data.get("titles") or {}
    sentences: list[str] = []
    for item in items[: opts.max_needs]:
        number = item.get("issue")
        phrase = issue_phrase(number, short_names.get(str(number)), title=titles.get(str(number)))
        sentences.append(f"{_NEW_LABELS.get(str(item.get('group')), 'New')}: {phrase}. ")
    if len(items) > opts.max_needs:
        sentences.append(f"And {len(items) - opts.max_needs} more are new.")
    return sentences


def _still_waiting_sentences(data: dict[str, Any], items: list[dict[str, Any]], opts: _Opts) -> list[str]:
    """What still waits on the operator, at most three named, marked as before when none is new."""
    needs_items = data.get("needs_items") or []
    if not needs_items:
        return []
    new_needs = {item.get("issue") for item in items if item.get("group") == "needs_you"}
    names = [issue_phrase(item) for item in needs_items[: opts.max_needs]]
    before = ", as before" if not (new_needs & {item.get("issue") for item in needs_items}) else ""
    listed = _join(names, final=", and ") if len(names) == len(needs_items) else ", ".join(names)
    return [f"Still waiting on you{before}: {listed}{_more_tail(len(needs_items), opts)}."]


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
    stalls = stall_sentences(data.get("stalls") or [])
    if not items:
        return " ".join(stalls) or "Nothing needs you."
    sentences = [_needs_count_sentence(data, items), *_needs_list_sentences(items, now, opts)]
    return " ".join([*sentences, *stalls])


def _needs_list_sentences(items: list[dict[str, Any]], now: datetime, opts: _Opts) -> list[str]:
    """The items named in order, the count of the rest, then a paused loop (VOICE-R15)."""
    spoken = needs_spoken(items, opts.max_needs)
    more = [f"And {spoken.more} more need you."] if spoken.more else []
    sentences: list[str] = []
    for item in spoken.named:
        sentences.extend(_needs_item_sentences(item, now, opts, with_issue=False))
    sentences.extend(more)
    for item in spoken.loop:
        sentences.extend(_needs_item_sentences(item, now, opts, with_issue=False))
    return sentences


def _needs_count_sentence(data: dict[str, Any], items: list[dict[str, Any]]) -> str:
    """How many things need the operator, then how many of each kind."""
    count = data.get("count") or len(items)
    noun = "thing" if count == 1 else "things"
    verb = "needs" if count == 1 else "need"
    kind_turns = [_kind_noun(kind, amount) for kind, amount in _kind_counts(items)]
    return f"{count} {noun} {verb} you: {_join(kind_turns)}."


def _kind_counts(items: list[dict[str, Any]]) -> list[tuple[Any, int]]:
    """How many items of each needs kind, in the order each kind first shows."""
    kinds: dict[Any, int] = {}
    for item in items:
        kind = (item.get("needs") or {}).get("kind") or item.get("kind")
        kinds[kind] = kinds.get(kind, 0) + 1
    return list(kinds.items())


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
        said = f"{_needs_verdict(data, issue)}: {clause}. {terminal}".strip()
        return _after_lost(data, now, said)
    return " ".join(_needs_item_sentences(items[0], now, opts, with_issue=True))


def _needs_verdict(data: dict[str, Any], issue: dict[str, Any]) -> str:
    """Whether one issue needs the operator; a count nobody could read is unknown (VOICE-R13)."""
    if data.get("count") is None:
        return f"I do not know whether {issue_phrase(issue)} needs you"
    return f"{_capitalised(issue_phrase(issue))}, does not need you"


def _after_lost(data: dict[str, Any], now: datetime, said: str) -> str:
    """An answer with the first lost source named in front of it (VOICE-R13)."""
    lost = _lost_details(data)
    return f"{_lost_sentence(lost[0], now)} {said}" if lost else said


def _running_needs_nothing(issue: dict[str, Any], now: datetime) -> str:
    """How a running issue stands; a lost log leaves its attempt unknown (VOICE-R13)."""
    if issue.get("attempt") is None:
        return "it is running, and I do not know which attempt or for how long"
    return f"it is running, attempt {issue.get('attempt')}, for {_for(now, issue.get('since'))}"


def _nothing_clause(issue: dict[str, Any], now: datetime) -> str:
    """How an issue that needs nothing stands, after ``does not need you``."""
    state = issue.get("state")
    clause = f"it is {state}"
    if state == "running":
        clause = _running_needs_nothing(issue, now)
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
