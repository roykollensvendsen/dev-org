"""What one delivery's window says it needs, and what dev-org does next.

The delivery window (:mod:`dev_org.core.observe.views.views.windows`) draws a header, its
log rows and a needs block. This module reads the facts of one delivery from
the log's records, and from them builds the header's attempt and engine rows,
the needs block (TMUX-R18, TMUX-R19), the next row (TMUX-R17), and the
window options a need sets (TMUX-R6). It draws nothing to a width.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log.schema import PAUSE_WORDS
from dev_org.core.observe.views.views.idle_spell import note_spell
from dev_org.core.observe.views.views.issue_state import local_time
from dev_org.core.observe.views.views.needs_facts import _facts, _issue_records, _last_of, _payload_str
from dev_org.core.observe.views.views.stall_words import STALL_WHY, stall_why, waits_on_owner
from dev_org.core.observe.views.views.text import clean_text
from dev_org.core.observe.views.views.text import moment_short as _moment_short
from dev_org.core.observe.views.views.text import record_text as _clean_text

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.core.observe.log.log import LogRecord
    from dev_org.core.observe.views.views.needs_facts import _Facts

#: A pause with one of these reasons needs the operator (TMUX-R17, TMUX-R22).
PAUSE_NEEDS_OPERATOR = frozenset({"no_credit", "no_access", "model_unknown"})

#: What the operator does about each such pause before the command that ends it.
_PAUSE_FIXES = {
    "no_credit": "add credit at the provider, then:",
    "no_access": "fix the key at the provider, then:",
    "model_unknown": "name a known model on [project] model in ~/.config/dev-org/config.toml, then:",
}

#: The command that ends a pause only the operator can end.
_RESUME = "dev-org start"

_FAILED_TEXT = re.compile(r"^attempt \d+ after [^:]+: (.*)$")
_WHEN_MERGES = re.compile(r"when #(\d+) merges")


@dataclass(frozen=True)
class _Needs:
    """The needs block below the header: its bar, its sentences, its commands."""

    bar: str
    sentences: str = ""
    commands: tuple[tuple[str | None, str], ...] = ()


def _at(record: LogRecord, read_at: datetime) -> datetime | None:
    """A record's time in the zone the window names."""
    return local_time(record.occurred_at, read_at.tzinfo)


def needs_kind(records: Sequence[LogRecord], issue: int, *, read_at: datetime) -> str | None:
    """What the delivery waits on the operator for, or None when it does not.

    One of ``question``, ``approval``, ``split`` or ``stopped`` (TMUX-R6).
    """
    return _facts(records, _issue_records(records, issue), read_at=read_at).need_kind


def window_options(
    records: Sequence[LogRecord], issue: int, *, read_at: datetime, read_failed: bool = False
) -> dict[str, str]:
    """The window options the delivery's need sets now (TMUX-R6).

    ``@devorg_need`` holds the kind and ``@waiting`` is ``box`` while the
    delivery waits on the operator; with no need both are gone, so the
    answer undoes them at the next drawing. A view that cannot read the log
    returns no options at all: the caller leaves the window's options as
    they were (TMUX-E16).
    """
    if read_failed:
        return {}
    kind = needs_kind(records, issue, read_at=read_at)
    if kind is None:
        return {}
    return {"@devorg_need": kind, "@waiting": "box"}


def _title_of(issue_records: Sequence[LogRecord]) -> str:
    """The title as recorded at ``delivery.picked``; ``title unknown`` when absent."""
    title = ""
    for record in issue_records:
        if record.event_type == "delivery.picked":
            named = _payload_str(record, "title")
            if named is not None:
                title = named
    return title or "title unknown"


def _attempt_row(facts: _Facts, read_at: datetime) -> str:
    """Row 3: the attempt, its failed count, and whether a model runs."""
    if facts.started is None or facts.current_attempt is None:
        return "attempt unknown"
    base = f"attempt {facts.current_attempt}, {facts.failures} of {facts.of_limit} failed"
    if facts.state not in {"running", "quiet"} or facts.engine_done:
        return f"{base}, no model runs"
    ends_by = _payload_str(facts.started, "ends_by")
    if ends_by is None:
        return base
    try:
        moment = datetime.fromisoformat(ends_by)
    except ValueError:
        return base
    return f"{base}, ends by {_moment_short(moment, read_at)}"


def _engine_row(facts: _Facts) -> str:
    """Row 4: engine, model and node, each unknown in its place."""
    if facts.started is None:
        return "engine unknown, model unknown, node unknown"
    parts: list[str] = []
    for key in ("engine", "model", "node"):
        value = _payload_str(facts.started, key)
        if value is None or value.lower() == "default":
            parts.append(f"{key} unknown")
        else:
            parts.append(value)
    return ", ".join(parts)


def _reason_words(text: str) -> str:
    """The reason half of a finished attempt's text, without its prefix."""
    match = _FAILED_TEXT.match(text)
    return match.group(1).strip() if match is not None else text


def _sentence(head: str, body: str) -> str:
    """One full sentence: ``head: body.`` with its final stop."""
    sentence = f"{head}: {body}" if body else head
    return sentence if sentence.endswith((".", "?", "!")) else f"{sentence}."


def _ask_sentence(ask: LogRecord, kind: str) -> str:
    """What an open ask asks, in full: the ``asks`` field, else its text."""
    asks = _payload_str(ask, "asks")
    if asks is not None:
        if asks.startswith('"') and asks.endswith('"') and asks != '"':
            return asks[1:-1]
        return asks
    text = _clean_text(ask.text)
    prefix = f"{kind}:"
    return text[len(prefix) :].strip() if text.startswith(prefix) else text


def _needs_for(
    facts: _Facts,
    issue: int,
    *,
    broken_since: datetime | None,
    log_error: str | None,
    read_at: datetime,
) -> _Needs:
    """The needs block the delivery's state gives it (TMUX-R18, TMUX-R19)."""
    if broken_since is not None:
        return _broken_needs(log_error, _moment_short(broken_since, read_at))
    if facts.need_kind is not None:
        return _needs_you(facts, issue)
    if facts.pause is not None and facts.state == "waiting":
        return _loop_needs(facts, issue)
    return _needs_nothing(facts, issue)


def _broken_needs(log_error: str | None, since: str) -> _Needs:
    """The needs block of a view that cannot read the log: what refused, and since when."""
    first = clean_text(log_error or "The log store has refused the connection").strip()
    if "since" not in first:
        first = f"{first} since {since}"
    return _Needs(
        bar="-- the view cannot read the log",
        sentences=f"{_sentence(first, '')} Only this view is affected: the delivery does not run through it.",
        commands=(("find the cause", "dev-org doctor"),),
    )


def _needs_nothing(facts: _Facts, issue: int) -> _Needs:
    """The needs block of a delivery that needs nothing: why it ended, or how to look in."""
    sentences = ""
    commands: _Commands = ()
    if facts.state in {"failed", "waiting"} and facts.finished is not None:
        sentences = _ended_sentence(facts, facts.finished)
    elif facts.state == "quiet":
        commands = (("look, or wait", f"dev-org transcript {issue}"),)
    return _Needs(bar=f"-- #{issue} needs nothing from you", sentences=sentences, commands=commands)


def _ended_sentence(facts: _Facts, finished: LogRecord) -> str:
    """Why the last attempt ended.

    A fault of the work reads failed; a cause outside it reads stopped here
    and waiting in the state word (TMUX-R19).
    """
    word = "failed" if facts.state == "failed" else "stopped"
    reason = _reason_words(_clean_text(finished.text)) or f"it {word}"
    return _sentence(f"Attempt {finished.attempt or facts.current_attempt} {word}", reason)


_Commands = tuple[tuple[str | None, str], ...]

#: How the bar names each kind of need; another kind reads ``a <kind>``.
_NEED_PHRASES = {
    "question": "a question",
    "approval": "an approval",
    "split": "a split",
    "stopped": "it stopped",
}


def _ask_field(ask: LogRecord | None, key: str) -> str | None:
    """One text field of the open ask; None when there is no ask or no such text."""
    return _payload_str(ask, key) if ask is not None else None


def _ask_or(ask: LogRecord | None, kind: str, fallback: str) -> str:
    """What the open ask asks, or ``fallback`` when nothing is open."""
    return _ask_sentence(ask, kind) if ask is not None else fallback


def _read_first_then(ask: LogRecord | None, label: str, answer: str) -> _Commands:
    """The ask's own read-first command when it names one, then the answer."""
    first = _ask_field(ask, "read_first")
    then: _Commands = ((label, _ask_field(ask, "answer_with") or answer),)
    return (("read first", first), *then) if first is not None else then


def _split_needs(facts: _Facts, issue: int) -> tuple[str, _Commands]:
    """A proposed split: read it, then say yes."""
    ask = facts.open_ask
    sentences = _ask_sentence(ask, "split") if ask is not None else _split_sentence(facts)
    read_first = _ask_field(ask, "read_first") or f"dev-org show {issue}"
    answer = _ask_field(ask, "answer_with") or f"dev-org approve {issue}"
    return sentences, (("read the proposed split", read_first), ("then say yes", answer))


def _question_needs(facts: _Facts, issue: int) -> tuple[str, _Commands]:
    """An open question: answer it, and read what led to it."""
    ask = facts.open_ask
    answer = _ask_field(ask, "answer_with") or f'dev-org answer {issue} "<your answer>"'
    first = _ask_field(ask, "read_first")
    read: tuple[str | None, str] = ("read what led to it", f"dev-org transcript {issue}")
    if first is not None:
        read = ("read first", first)
    return _ask_or(ask, "question", ""), (("answer with", answer), read)


def _approval_needs(facts: _Facts, issue: int) -> tuple[str, _Commands]:
    """An approval: read first when the ask says so, then approve."""
    ask = facts.open_ask
    return _ask_or(ask, "approval", ""), _read_first_then(ask, "then approve", f"dev-org approve {issue}")


def _stopped_needs(facts: _Facts, issue: int) -> tuple[str, _Commands]:
    """Stopped: the attempts are used up, or the operator stopped the delivery."""
    ask = facts.open_ask
    kind = facts.need_kind or "question"
    used_up = f"{facts.failures} of {facts.of_limit} attempts failed.{_last_cause(facts)}"
    sentences = _ask_or(ask, kind, used_up)
    return sentences, _read_first_then(ask, "deliver it again", f"dev-org deliver {issue}")


def _last_cause(facts: _Facts) -> str:
    """Why the last attempt failed, as a sentence after a space; empty without a failed end (TMUX-R19)."""
    finished = facts.finished
    if finished is None or finished.payload.get("outcome") != "failed":
        return ""
    reason = _reason_words(_clean_text(finished.text)) or "it failed"
    return " " + _sentence(f"Attempt {finished.attempt or facts.current_attempt} failed", reason)


_NEED_STEPS = {
    "split": _split_needs,
    "question": _question_needs,
    "approval": _approval_needs,
}


def _needs_you(facts: _Facts, issue: int) -> _Needs:
    """The needs block of a delivery that waits on the operator."""
    kind = facts.need_kind or "question"
    bar = f"-- #{issue} needs you: {_NEED_PHRASES.get(kind, f'a {kind}')}"
    sentences, commands = _NEED_STEPS.get(kind, _stopped_needs)(facts, issue)
    return _Needs(bar=bar, sentences=sentences, commands=commands)


def _split_sentence(facts: _Facts) -> str:
    """The split sentence when no ask carries it: out of time, criteria claimed."""
    criteria = facts.finished.payload.get("criteria") if facts.finished is not None else None
    if isinstance(criteria, dict):
        return f"Out of time with {criteria.get('met')} of {criteria.get('of')} criteria met (claimed)."
    return "Out of time with work unfinished (claimed)."


def _loop_needs(facts: _Facts, issue: int) -> _Needs:
    """The needs block of a delivery waiting on the paused loop (TMUX-E15)."""
    pause = facts.pause
    assert pause is not None  # noqa: S101 - the caller checked the pause stands
    reason = _payload_str(pause, "reason") or ""
    text = _clean_text(pause.text).split(";")[0].strip()
    if not text:
        text = reason.replace("_", " ")
    first = text[0].upper() + text[1:] if text else text
    if first and not first.endswith((".", "?", "!")):
        first = f"{first}."
    sentences = f"{first} #{issue} keeps its work and waits."
    commands: tuple[tuple[str | None, str], ...] = ()
    if reason in PAUSE_NEEDS_OPERATOR:
        label = _PAUSE_FIXES.get(reason, "then:")
        resume = _payload_str(pause, "resumes") or _RESUME
        commands = ((label, resume),)
    return _Needs(bar="-- the loop needs you: it is paused", sentences=sentences, commands=commands)


@dataclass(frozen=True)
class _Delivery:
    """What a next step is worded from: the facts, and the records behind them."""

    facts: _Facts
    issue: int
    records: Sequence[LogRecord]
    issue_records: Sequence[LogRecord]


def _next_running(delivery: _Delivery) -> str:
    """Running: the engine's turn or the checks after it, also when the loop has stopped."""
    if delivery.facts.loop_stopped:
        return "runs on after the stop; no merge"
    return "local checks, then push" if delivery.facts.engine_done else "engine turn, then local checks"


def _next_checking(delivery: _Delivery) -> str:
    """Checking: the pull request's checks, then the merge or the operator's approval."""
    facts = delivery.facts
    if facts.loop_stopped:
        return "no merge until dev-org start"
    checks = f"checks on PR #{facts.pr_number}" if facts.pr_number is not None else "checks"
    return f"{checks}, then your approval" if facts.protected else f"{checks}, then merge"


def _following_attempt(facts: _Facts) -> str:
    """The attempt that comes after the current one, as ``attempt 2``."""
    return f"attempt {(facts.current_attempt or 1) + 1}"


def _next_failed(delivery: _Delivery) -> str:
    """Failed, with attempts left: the next one, and how many have failed."""
    facts = delivery.facts
    return f"{_following_attempt(facts)} follows, {facts.failures} of {facts.of_limit} failed"


def _next_waiting(delivery: _Delivery) -> str:
    """Waiting: on the paused loop, on another issue, or on a stopped loop."""
    facts = delivery.facts
    following = _following_attempt(facts)
    if facts.pause is not None:
        return f"{following} when the loop resumes"
    merges = _waiting_on_issue(delivery)
    if merges is not None:
        return f"{following} when #{merges} merges"
    if facts.loop_stopped:
        return f"{following} when the loop resumes"
    return _said_next(facts.finished) or "unknown"


#: What dev-org does with work that used its last try: it sets it aside, and
#: waits on nobody (DEL-R14), so the words name no step for the operator.
_SET_ASIDE = "set aside: nothing more starts"

#: The next step by what the delivery needs of the operator (TMUX-R17).
_NEXT_BY_NEED: dict[str | None, str] = {
    "question": "nothing until you answer",
    "approval": "nothing until you approve",
    "split": "nothing until you approve",
    "stopped": _SET_ASIDE,
}

#: The next step by state when no need above holds: fixed words, or how to word them (TMUX-R17).
_NEXT_BY_STATE: dict[str, str | Callable[[_Delivery], str]] = {
    "running": _next_running,
    "quiet": "wait for a sign of life",
    "checking": _next_checking,
    "partial": "nothing until you approve",
    "failed": _next_failed,
    "waiting": _next_waiting,
    "done": "nothing: the delivery has ended",
}

#: The states where dev-org works on, whatever the delivery needs of the operator.
_AT_WORK = frozenset({"running", "quiet", "checking"})


def _next_needed(facts: _Facts) -> str | None:
    """What the operator must do first; None when the state decides instead."""
    if facts.state in _AT_WORK or (facts.state == "partial" and facts.need_kind != "question"):
        return None
    return _NEXT_BY_NEED.get(facts.need_kind)


def _next_row(
    records: Sequence[LogRecord], issue_records: Sequence[LogRecord], facts: _Facts, issue: int
) -> str:
    """Row 7: what dev-org does next by itself, per its state (TMUX-R17)."""
    step = _next_needed(facts) or _NEXT_BY_STATE.get(facts.state, "unknown")
    if isinstance(step, str):
        return step
    return step(_Delivery(facts=facts, issue=issue, records=records, issue_records=issue_records))


def _said_next(finished: LogRecord | None) -> str | None:
    """What the end of an attempt says follows, when it says so."""
    return _payload_str(finished, "next") if finished is not None else None


def _waiting_on_issue(delivery: _Delivery) -> int | None:
    """The issue a waiting delivery waits on, when the log names it."""
    words = _said_next(_last_of(delivery.issue_records, "delivery.finished"))
    match = _WHEN_MERGES.search(words or "")
    if match is not None:
        return int(match.group(1))
    return _held_by(delivery.records, delivery.issue)


def _held_by(records: Sequence[LogRecord], issue: int) -> int | None:
    """The issue the idle loop last said holds this one back."""
    for record in reversed(records):
        if record.event_type != "loop.idle":
            continue
        waiting = record.payload.get("waiting")
        held_by = record.payload.get("held_by")
        if isinstance(waiting, list) and issue in waiting and isinstance(held_by, list) and held_by:
            return held_by[0] if isinstance(held_by[0], int) else None
    return None


#: The journal events that open and clear a stall (epic #1605, issue #2469).
STALL_OPENS = "flow.stalled"
STALL_CLEARS = "flow.unstalled"
#: The merge pass passed over a stalled blocker, which takes the stalls behind it off the owner.
STALL_RELIEVED = "flow.relieved"


def _stall_key(record: Mapping[str, object]) -> tuple[str, str] | None:
    """The rule and subject a stall record is about, or None for any other record."""
    if record.get("event_type") not in {STALL_OPENS, STALL_CLEARS}:
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return None
    return str(payload.get("rule") or ""), str(payload.get("subject") or "")


def _age_minutes(when: object, read_at: datetime) -> int:
    """Whole minutes from a journal time to ``read_at``; 0 for a time that cannot be read."""
    try:
        start = datetime.fromisoformat(str(when or ""))
    except ValueError:
        return 0
    if start.tzinfo is None:
        start = start.replace(tzinfo=read_at.tzinfo)
    return max(0, int((read_at - start).total_seconds() // 60))


def open_stalls(
    records: Sequence[Mapping[str, object]], read_at: datetime, closed: Iterable[str] = ()
) -> list[dict[str, object]]:
    """Each stall no later record cleared: ``rule``, ``subject`` and ``age_minutes`` (issue #2469).

    A ``flow.unstalled`` with the same rule and subject clears a stall; a subject in
    ``closed`` (a pull request or issue that has closed) leaves too. A repeated
    ``flow.stalled`` keeps the first one's time. One pass over the records, so a
    long journal still draws at once.
    """
    return open_needs(records, read_at, closed)[0]


def merged_stalls(
    from_trace: list[dict[str, object]], remembered: list[dict[str, object]]
) -> list[dict[str, object]]:
    """The trace's open stalls, then each one only the stall watch's own memory still holds.

    Every Needs you surface joins the two this one way, so each lists the same
    stalls (BOX-R5). A remembered stall that waits on someone other than the
    owner stays out (issue #5549).
    """
    seen = {(stall.get("rule"), stall.get("subject")) for stall in from_trace}
    mine = (s for s in remembered if waits_on_owner(s))
    return [*from_trace, *(s for s in mine if (s.get("rule"), s.get("subject")) not in seen)]


def open_stall_rows(
    records: Sequence[Mapping[str, object]], read_at: datetime, closed: Iterable[str] = ()
) -> list[str]:
    """One Needs you row per open stall, naming its subject, rule and age in minutes."""
    return [stall_need_line(s) for s in open_stalls(records, read_at, closed)]


def stall_need_line(stall: Mapping[str, object]) -> str:
    """One open stall as every surface words it: its subject, rule and age (BOX-R5, issue #4814).

    The voice answer says the same words; ``dev_org.entries.voice.say.needs`` keeps its
    own copy, since the voice may not import the core, and a test holds them equal.
    The rule reads in the plain words of ``stall_words`` (issue #5549).
    """
    return f"{stall['subject']}  {stall_why(str(stall['rule']))}, {stall['age_minutes']} min"


def stall_count_words(count: int) -> str:
    """How many open stalls wait on the owner, said before their list (BOX-R4)."""
    return "1 stall waits on you" if count == 1 else f"{count} stalls wait on you"


def spell_need_line(spell: Mapping[str, object]) -> str:
    """One open idle spell on the owner as a Needs you line: its blocker, who waits, and its age."""
    waiting = f"{spell['count']} issues wait on your decision"
    return f"{spell['blocker']}  lanes idle: {waiting}, {spell['age_minutes']} min"


def spell_count_words(count: int) -> str:
    """How many idle spells wait on the owner, said before their list (BOX-R4)."""
    return "1 idle spell waits on you" if count == 1 else f"{count} idle spells wait on you"


def _note_stall(opened: dict[tuple[str, str], object], record: Mapping[str, object]) -> None:
    """Open or clear the stall one record is about; any other record changes nothing.

    A stall whose record says its relief waits on someone other than the owner
    never opens: it is not the owner's to answer (issue #5549).
    """
    key = _stall_key(record)
    if key is None:
        return
    if record.get("event_type") == STALL_CLEARS or not waits_on_owner(_payload_of(record)):
        opened.pop(key, None)
    elif key not in opened:
        opened[key] = record.get("occurred_at")


def _payload_of(record: Mapping[str, object]) -> Mapping[str, object]:
    """A record's payload, or nothing when it has none."""
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def _blocked_by(record: Mapping[str, object]) -> str:
    """The blocker a stall or relief record names, as text; empty when it names none."""
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("blocked_by") or payload.get("blocker") or "")


def _note_relief(
    opened: dict[tuple[str, str], object], blockers: dict[tuple[str, str], str], record: Mapping[str, object]
) -> None:
    """Remember a stall's blocker; a ``flow.relieved`` clears each stall behind it (issue #4384).

    Once the merge pass relieves a blocker, dev-org itself has acted on the stalls
    behind it, so they no longer wait on the owner.
    """
    blocker = _blocked_by(record)
    key = _stall_key(record)
    if key is not None and key not in opened:
        blockers.pop(key, None)
    elif key is not None and blocker:
        blockers.setdefault(key, blocker)
    if record.get("event_type") != STALL_RELIEVED or not blocker:
        return
    for gone in [k for k, b in blockers.items() if b == blocker]:
        opened.pop(gone, None)
        blockers.pop(gone)


def _read_trace(
    records: Iterable[Mapping[str, object]],
) -> tuple[dict[tuple[str, str], object], dict[str, object] | None]:
    """The open stalls and the open idle spell, in one pass over the records (issue #3826)."""
    opened: dict[tuple[str, str], object] = {}
    blockers: dict[tuple[str, str], str] = {}
    spell: dict[str, object] | None = None
    for record in records:
        _note_stall(opened, record)
        _note_relief(opened, blockers, record)
        spell = note_spell(spell, record)
    return opened, spell


def open_needs(
    records: Iterable[Mapping[str, object]], read_at: datetime, closed: Iterable[str] = ()
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """The open stalls, and each open idle spell that waits on the owner, in one pass.

    A spell is the owner's when its top blocker's skip reasons name the owner's
    decision (``OWNER_WORDS``). A spell a relief rule acted on, or that filed a
    lesson, is left to dev-org and gives nothing (issue #3826). Each spell holds
    ``blocker``, ``count`` (the issues waiting on it) and ``age_minutes``.
    """
    opened, spell = _read_trace(records)
    gone = set(closed)
    stalls = [
        {"rule": rule, "subject": subject, "age_minutes": _age_minutes(when, read_at), "why": stall_why(rule)}
        for (rule, subject), when in opened.items()
        if subject not in gone
    ]
    if spell is None or not spell["owner"] or spell.get("acted"):
        return stalls, []
    age = _age_minutes(spell["since"], read_at)
    return stalls, [{"blocker": spell["blocker"], "count": spell["count"], "age_minutes": age}]


#: The ``loop.paused`` reasons the board loop writes when the provider refuses (DEL-R20).
PROVIDER_REFUSALS = frozenset({"model_unknown", "no_credit", "no_access", "limit_reached"})


def _refusal_record(records: Iterable[Mapping[str, object]]) -> Mapping[str, object] | None:
    """The trace record of the provider refusal the loop still stands paused on, or None."""
    standing: Mapping[str, object] | None = None
    for record in records:
        kind = record.get("event_type") or record.get("type")
        payload = record.get("payload")
        if kind == "loop.paused" and isinstance(payload, dict) and payload.get("reason") in PROVIDER_REFUSALS:
            standing = record
        elif kind in {"loop.resumed", "loop.stopping", "loop.started"}:
            standing = None
    return standing


def open_refusal(records: Iterable[Mapping[str, object]]) -> Mapping[str, object] | None:
    """The payload of the provider refusal the loop still stands paused on in a trace, or None."""
    record = _refusal_record(records)
    return None if record is None else _payload_of(record)


def _open_shortage(records: Iterable[Mapping[str, object]]) -> Mapping[str, object] | None:
    """The payload of the ``hub_short`` pause the loop still stands on in a trace, or None (DEL-R50)."""
    standing: Mapping[str, object] | None = None
    for record in records:
        kind = record.get("event_type") or record.get("type")
        payload = record.get("payload")
        if kind == "loop.paused" and isinstance(payload, dict) and payload.get("reason") == "hub_short":
            standing = payload
        elif kind in {"loop.resumed", "loop.stopping", "loop.started"}:
            standing = None
    return standing


def _gb(value: object) -> str:
    """A byte count as gigabytes with one decimal, or a question mark when it is unknown."""
    return f"{value / 1024**3:.1f} GB" if isinstance(value, int) else "?"


def short_disk_lines(records: Iterable[Mapping[str, object]]) -> list[str]:
    """The NEEDS YOU line of a loop paused on a full disk: the folder and the room it is short."""
    payload = _open_shortage(records)
    if payload is None:
        return []
    free, short, floor = (_gb(payload.get(key)) for key in ("free_bytes", "short_bytes", "floor_bytes"))
    folder = payload.get("folder")
    return [f"the hub is short of disk room: {folder} has {free} free, {short} under its {floor} floor"]


def refusal_lines(records: Iterable[Mapping[str, object]]) -> list[str]:
    """The NEEDS YOU lines of a standing provider refusal: its words, then what to do (issue #5443)."""
    payload = open_refusal(records)
    if payload is None:
        return []
    return [
        f"the model provider refused ({payload.get('reason')}): {payload.get('error')}",
        f"  {payload.get('asks')}",
    ]


@dataclass(frozen=True)
class LoopNeed:
    """A paused loop only the owner can start again: the ``loop`` item of NEEDS YOU (CLI-R12)."""

    title: str
    refused: str
    fix: str
    command: str
    paused_at: str


def loop_need(records: Iterable[Mapping[str, object]]) -> LoopNeed | None:
    """The ``loop`` item of a standing provider refusal, or None when no pause waits on the owner.

    A refusal that names when its limit resets ends by itself, so it is no item.
    """
    record = _refusal_record(records)
    if record is None or _payload_of(record).get("resumes"):
        return None
    payload = _payload_of(record)
    reason = str(payload.get("reason"))
    words = " ".join(str(payload.get("error")).split())  # an engine's error may span lines
    title = PAUSE_WORDS.get(reason, reason.replace("_", " "))
    return LoopNeed(
        title=title[0].upper() + title[1:],
        refused=clean_text(f"the model provider refused ({reason}): {words}"),
        fix=_PAUSE_FIXES.get(reason, "raise the limit at the provider, then:"),
        command=_RESUME,
        paused_at=str(record.get("occurred_at") or ""),
    )


#: The stall words this view hands on, so the terminal view reads them through its contract.
__all__ = [
    "STALL_WHY",
    "LoopNeed",
    "loop_need",
    "merged_stalls",
    "open_needs",
    "open_stalls",
    "spell_count_words",
    "spell_need_line",
    "stall_need_line",
    "stall_why",
    "waits_on_owner",
]
