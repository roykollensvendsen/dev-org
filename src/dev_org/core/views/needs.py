"""What one delivery's window says it needs, and what dev-org does next.

The delivery window (:mod:`dev_org.core.views.windows`) draws a header, its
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

from dev_org.core.views.issue_state import issue_state, local_time
from dev_org.core.views.text import clean_text
from dev_org.core.views.text import moment_short as _moment_short
from dev_org.core.views.text import record_text as _clean_text

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from dev_org.core.log import LogRecord

#: A pause with one of these reasons needs the operator (TMUX-R17, TMUX-R22).
PAUSE_NEEDS_OPERATOR = frozenset({"no_credit", "no_access"})

_FAILED_TEXT = re.compile(r"^attempt \d+ after [^:]+: (.*)$")
_PR_TEXT = re.compile(r"#(\d+)")
_WHEN_MERGES = re.compile(r"when #(\d+) merges")


@dataclass(frozen=True)
class _Facts:
    """What one issue's records, and the loop's, say about the delivery."""

    state: str
    need_kind: str | None
    started: LogRecord | None
    finished: LogRecord | None
    open_ask: LogRecord | None
    current_attempt: int | None
    failures: int
    of_limit: int
    pr_number: int | None
    protected: bool
    engine_done: bool
    pause: LogRecord | None
    loop_stopped: bool


@dataclass(frozen=True)
class _Needs:
    """The needs block below the header: its bar, its sentences, its commands."""

    bar: str
    sentences: str = ""
    commands: tuple[tuple[str | None, str], ...] = ()


def _payload_str(record: LogRecord, key: str) -> str | None:
    """One payload field as text, cleaned; None when it is not text or is empty."""
    value = record.payload.get(key)
    if not isinstance(value, str):
        return None
    text = clean_text(value).strip()
    return text or None


def _payload_int(record: LogRecord, key: str) -> int | None:
    """One payload field as a whole number; None when it is not one."""
    value = record.payload.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _at(record: LogRecord, read_at: datetime) -> datetime | None:
    """A record's time in the zone the window names."""
    return local_time(record.occurred_at, read_at.tzinfo)


def _issue_records(records: Sequence[LogRecord], issue: int) -> list[LogRecord]:
    """One issue's own records, in log order."""
    return [record for record in records if record.issue == issue]


def _open_ask(issue_records: Sequence[LogRecord]) -> LogRecord | None:
    """The newest unanswered ``NEEDS YOU`` of the issue, if one waits."""
    answered = {
        record.payload.get("asked_event")
        for record in issue_records
        if record.event_type == "operator.answered"
    }
    open_asks = [
        record
        for record in issue_records
        if record.event_type == "operator.asked" and record.event_id not in answered
    ]
    return open_asks[-1] if open_asks else None


def _loop_pause(records: Sequence[LogRecord]) -> LogRecord | None:
    """The open ``LOOP PAUSED`` record, if the loop stands paused."""
    pause: LogRecord | None = None
    for record in records:
        if record.event_type == "loop.paused":
            pause = record
        elif record.event_type in {"loop.resumed", "loop.stopped"}:
            pause = None
    return pause


def _loop_stopped(records: Sequence[LogRecord]) -> bool:
    """Whether the loop stands stopped, as the operator asked."""
    stopped = False
    for record in records:
        if record.event_type == "loop.started":
            stopped = False
        elif record.event_type == "loop.stopped":
            stopped = True
    return stopped


def _pr_number(issue_records: Sequence[LogRecord]) -> int | None:
    """The pull request number the newest ``PR opened`` names."""
    for record in reversed(issue_records):
        if record.event_type != "pr.opened":
            continue
        number = _payload_int(record, "pr")
        if number is not None:
            return number
        match = _PR_TEXT.search(record.text)
        return int(match.group(1)) if match is not None else None
    return None


def _is_protected(issue_records: Sequence[LogRecord]) -> bool:
    """Whether a pull request of the issue waits on a protected class."""
    for record in issue_records:
        if record.event_type == "pr.blocked" and _payload_str(record, "reason") == "protected":
            return True
        labels = record.payload.get("labels") if record.event_type == "pr.opened" else None
        if isinstance(labels, list) and any(
            isinstance(label, str) and "protected" in label for label in labels
        ):
            return True
    return False


def _failures_of(
    started: LogRecord | None, issue_records: Sequence[LogRecord], current: int | None
) -> tuple[int, int]:
    """The failed attempts counted apart, and the limit they count against.

    The count is the failures the current attempt's start recorded, plus
    its own failed end when it has one; the finished records of the whole
    delivery say the same, and the larger reading stands so a fixture that
    carries only the start still counts right (the vocabulary).
    """
    of_limit = _payload_int(started, "of") if started is not None else None
    finished = [record for record in issue_records if record.event_type == "delivery.finished"]
    latest = finished[-1] if finished else None
    base = (_payload_int(started, "failures") or 0) if started is not None else 0
    own = (
        1
        if latest is not None and latest.payload.get("outcome") == "failed" and latest.attempt == current
        else 0
    )
    counted = sum(1 for record in finished if record.payload.get("outcome") == "failed")
    return max(base + own, counted), of_limit or 3


def _facts(records: Sequence[LogRecord], issue_records: Sequence[LogRecord], *, read_at: datetime) -> _Facts:
    """The state of one delivery, from its records and the loop's."""
    started_records = [record for record in issue_records if record.event_type == "delivery.started"]
    started = started_records[-1] if started_records else None
    current = started.attempt if started is not None else None
    if current is None:
        attempts = [record.attempt for record in issue_records if record.attempt is not None]
        current = attempts[-1] if attempts else None
    finished_records = [record for record in issue_records if record.event_type == "delivery.finished"]
    finished = finished_records[-1] if finished_records else None
    failures, of_limit = _failures_of(started, issue_records, current)
    ask = _open_ask(issue_records)
    engine_done = any(
        record.event_type == "session.ended" and record.attempt == current for record in issue_records
    )
    base = issue_state(issue_records, read_at=read_at) if issue_records else "ready"
    need_kind: str | None = None
    if any(record.event_type in {"pr.merged", "issue.closed"} for record in issue_records):
        state = "done"
    elif ask is not None:
        need_kind = _payload_str(ask, "kind") or "question"
        state = "partial" if need_kind == "split" else "needs you"
    elif finished is not None and finished.payload.get("outcome") == "partial":
        state, need_kind = "partial", "split"
    elif (
        base == "failed"
        and failures >= of_limit
        and finished is not None
        and finished.payload.get("outcome") == "failed"
    ):
        # Three of three failed: needs you, of the kind stopped (the vocabulary).
        state, need_kind = "needs you", "stopped"
    elif base == "partial":
        state, need_kind = "partial", "split"
    else:
        state = base
    return _Facts(
        state=state,
        need_kind=need_kind,
        started=started,
        finished=finished,
        open_ask=ask,
        current_attempt=current,
        failures=failures,
        of_limit=of_limit,
        pr_number=_pr_number(issue_records),
        protected=_is_protected(issue_records),
        engine_done=engine_done,
        pause=_loop_pause(records),
        loop_stopped=_loop_stopped(records),
    )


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
        first = log_error or "The log store has refused the connection"
        first = clean_text(first).strip()
        if "since" not in first:
            first = f"{first} since {_moment_short(broken_since, read_at)}"
        sentences = _sentence(first, "") if first.endswith((".", "?", "!")) else f"{first}."
        sentences = f"{sentences} Only this view is affected: the delivery does not run through it."
        return _Needs(
            bar="-- the view cannot read the log",
            sentences=sentences,
            commands=(("find the cause", "dev-org doctor"),),
        )
    if facts.need_kind is not None:
        return _needs_you(facts, issue)
    if facts.pause is not None and facts.state == "waiting":
        return _loop_needs(facts, issue)
    if facts.state in {"failed", "waiting"} and facts.finished is not None:
        # A fault of the work reads failed; a cause outside it reads stopped here
        # and waiting in the state word (TMUX-R19).
        word = "failed" if facts.state == "failed" else "stopped"
        reason = _reason_words(_clean_text(facts.finished.text)) or f"it {word}"
        number = facts.finished.attempt or facts.current_attempt
        return _Needs(
            bar=f"-- #{issue} needs nothing from you",
            sentences=_sentence(f"Attempt {number} {word}", reason),
        )
    if facts.state == "quiet":
        return _Needs(
            bar=f"-- #{issue} needs nothing from you",
            commands=(
                ("look, speak to it, or wait", f"dev-org transcript {issue}"),
                (None, f'dev-org say {issue} "<your words>"'),
            ),
        )
    return _Needs(bar=f"-- #{issue} needs nothing from you")


def _needs_you(facts: _Facts, issue: int) -> _Needs:
    """The needs block of a delivery that waits on the operator."""
    kind = facts.need_kind or "question"
    phrase = {
        "question": "a question",
        "approval": "an approval",
        "split": "a split",
        "stopped": "it stopped",
    }.get(kind, f"a {kind}")
    bar = f"-- #{issue} needs you: {phrase}"
    ask = facts.open_ask
    if kind == "split":
        sentences = _ask_sentence(ask, kind) if ask is not None else _split_sentence(facts)
        read_first = (_payload_str(ask, "read_first") if ask is not None else None) or f"dev-org show {issue}"
        answer = (_payload_str(ask, "answer_with") if ask is not None else None) or f"dev-org approve {issue}"
        return _Needs(
            bar=bar,
            sentences=sentences,
            commands=(("read the proposed split", read_first), ("then say yes", answer)),
        )
    if kind == "question":
        sentences = _ask_sentence(ask, kind) if ask is not None else ""
        answer = (_payload_str(ask, "answer_with") if ask is not None else None) or (
            f'dev-org answer {issue} "<your answer>"'
        )
        question_first = _payload_str(ask, "read_first") if ask is not None else None
        read_command = (
            ("read first", question_first)
            if question_first is not None
            else ("read what led to it", f"dev-org transcript {issue}")
        )
        return _Needs(
            bar=bar,
            sentences=sentences,
            commands=(
                ("answer with", answer),
                read_command,
            ),
        )
    if kind == "approval":
        sentences = _ask_sentence(ask, kind) if ask is not None else ""
        answer = (_payload_str(ask, "answer_with") if ask is not None else None) or f"dev-org approve {issue}"
        commands: list[tuple[str | None, str]] = []
        approval_first = _payload_str(ask, "read_first") if ask is not None else None
        if approval_first is not None:
            commands.append(("read first", approval_first))
        commands.append(("then approve", answer))
        return _Needs(bar=bar, sentences=sentences, commands=tuple(commands))
    # stopped: the attempts are used up, or the operator stopped the delivery.
    if ask is not None:
        sentences = _ask_sentence(ask, kind)
    else:
        sentences = f"{facts.failures} of {facts.of_limit} attempts failed."
    answer = (_payload_str(ask, "answer_with") if ask is not None else None) or f"dev-org deliver {issue}"
    stopped_commands: list[tuple[str | None, str]] = []
    stopped_first = _payload_str(ask, "read_first") if ask is not None else None
    if stopped_first is not None:
        stopped_commands.append(("read first", stopped_first))
    stopped_commands.append(("deliver it again", answer))
    return _Needs(bar=bar, sentences=sentences, commands=tuple(stopped_commands))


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
        label = {
            "no_credit": "add credit at the provider, then:",
            "no_access": "fix the key at the provider, then:",
        }.get(reason, "then:")
        resume = _payload_str(pause, "resumes") or "dev-org start"
        commands = ((label, resume),)
    return _Needs(bar="-- the loop needs you: it is paused", sentences=sentences, commands=commands)


def _next_row(  # noqa: C901, PLR0911, PLR0912 - one branch per row of the state table
    records: Sequence[LogRecord], issue_records: Sequence[LogRecord], facts: _Facts, issue: int
) -> str:
    """Row 7: what dev-org does next by itself, per its state (TMUX-R17)."""
    state = facts.state
    if state == "running":
        if facts.loop_stopped:
            return "runs on after the stop; no merge"
        return "local checks, then push" if facts.engine_done else "engine turn, then local checks"
    if state == "quiet":
        return "wait for a sign of life"
    if state == "checking":
        if facts.loop_stopped:
            return "no merge until dev-org start"
        tail = "then your approval" if facts.protected else "then merge"
        return (
            f"checks on PR #{facts.pr_number}, {tail}" if facts.pr_number is not None else f"checks, {tail}"
        )
    if facts.need_kind == "question":
        return "nothing until you answer"
    if facts.need_kind in {"approval", "split"} or state == "partial":
        return "nothing until you approve"
    if facts.need_kind == "stopped":
        return "nothing until you deliver it again"
    if state == "failed":
        following = (facts.current_attempt or 1) + 1
        return f"attempt {following} follows, {facts.failures} of {facts.of_limit} failed"
    if state == "waiting":
        following = (facts.current_attempt or 1) + 1
        if facts.pause is not None:
            return f"attempt {following} when the loop resumes"
        merges = _waiting_on_issue(records, issue_records, issue)
        if merges is not None:
            return f"attempt {following} when #{merges} merges"
        if facts.loop_stopped:
            return f"attempt {following} when the loop resumes"
        following_text = _payload_str(facts.finished, "next") if facts.finished is not None else None
        return following_text or "unknown"
    if state == "done":
        return "nothing: the delivery has ended"
    return "unknown"


def _waiting_on_issue(
    records: Sequence[LogRecord], issue_records: Sequence[LogRecord], issue: int
) -> int | None:
    """The issue a waiting delivery waits on, when the log names it."""
    finished = None
    for record in issue_records:
        if record.event_type == "delivery.finished":
            finished = record
    if finished is not None:
        words = _payload_str(finished, "next")
        if words is not None:
            match = _WHEN_MERGES.search(words)
            if match is not None:
                return int(match.group(1))
    for record in reversed(records):
        if record.event_type != "loop.idle":
            continue
        waiting = record.payload.get("waiting")
        held_by = record.payload.get("held_by")
        if isinstance(waiting, list) and issue in waiting and isinstance(held_by, list) and held_by:
            first = held_by[0]
            return first if isinstance(first, int) else None
    return None


#: The journal events that open and clear a stall (epic #1605, issue #2469).
STALL_OPENS = "flow.stalled"
STALL_CLEARS = "flow.unstalled"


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
    opened = _opened_stalls(records)
    gone = set(closed)
    return [
        {"rule": rule, "subject": subject, "age_minutes": _age_minutes(when, read_at)}
        for (rule, subject), when in opened.items()
        if subject not in gone
    ]


def open_stall_rows(
    records: Sequence[Mapping[str, object]], read_at: datetime, closed: Iterable[str] = ()
) -> list[str]:
    """One Needs you row per open stall, naming its subject, rule and age in minutes."""
    return [
        f"{s['subject']}  stalled: {s['rule']}, {s['age_minutes']} min"
        for s in open_stalls(records, read_at, closed)
    ]


def _opened_stalls(records: Sequence[Mapping[str, object]]) -> dict[tuple[str, str], object]:
    """The first open time of each stall that no later record cleared, by rule and subject."""
    opened: dict[tuple[str, str], object] = {}
    for record in records:
        key = _stall_key(record)
        if key is None:
            continue
        if record.get("event_type") == STALL_CLEARS:
            opened.pop(key, None)
        elif key not in opened:
            opened[key] = record.get("occurred_at")
    return opened
