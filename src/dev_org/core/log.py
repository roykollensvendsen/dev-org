"""The log store: one record shape, one closed catalogue, one order.

The log is the only record of what dev-org did (LOG-R1). This module owns
the contract every writer and every view shares:

- :class:`LogRecord` is the one ``dev-org.event.v1`` shape (LOG-R2), with
  the fields, names and required payloads of the field table on the log
  page. A writer builds a record with :func:`make_record`, which checks
  the event against the closed catalogue and its required payload.
- The catalogue is the generated file :mod:`dev_org.core.log_catalogue`,
  read from the table on the log page (LOG-R3). A name that is not in it
  cannot be written; :meth:`FileLogStore.append` refuses it again at the
  store gate, so no writer path can bypass the list.
- :class:`FileLogStore` numbers each event as it arrives (``seq``) and
  reads oldest first, newest last (LOG-R4). While the store file cannot
  be written, the event is kept in the same shape in ``kept.jsonl``,
  with ``seq`` and ``recorded_at`` null, and :meth:`FileLogStore.flush_kept`
  writes the kept events in order before anything new (LOG-R2).
- The store survives a torn write (LOG-R32): :meth:`FileLogStore.append`
  writes each event in one atomic ``write`` and, before appending, heals
  a torn tail a previous kill left (a partial line with no trailing
  newline), so the trace always ends with a whole line. A reader that
  meets a torn tail skips it once, warns, and reads the rest; the loop
  round never stops on it.

Readers are the tolerant side (LOG-R22): :meth:`LogRecord.from_dict`
accepts a field, an event or a code it does not know, preserves it, and
never drops the record. An unknown event reads with the word
``unknown event`` and its name as the text (LOG-R3).

The store's place comes from one setting, ``DEVORG_LOG_DIR``, or from the
operator default under the state folder; the composition root in
``dev_org.service`` chooses the concrete store (ADR-DEV-012). No message
raised here prints the store's address. While running under a test, a
writer refuses to write when either place is the operator's (LOG-R9).

This module is core policy, not an engine or board adapter: it talks only
to dev-org's own log files. :class:`LoopLog` is the loop's writer (LOG-R5,
LOG-R6, LOG-R7): it opens every start it writes and closes it again, writes
``idle`` when a look starts nothing, writes one ``QUIET`` per silent attempt,
and refuses a record that claims more than the engine stated. The printed
page (slice 3) builds on the same contract.
"""

from __future__ import annotations

import dataclasses
import fcntl
import json
import os
import re
import secrets
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, TypeGuard, cast

from dev_org.core.log_catalogue import EVENT_CATALOGUE
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable

#: The one record shape every event reaches the store in (LOG-R2).
SCHEMA = "dev-org.event.v1"

#: The one setting that names the log's place: the folder holding both
#: the store file and the kept-events file (LOG-R9).
LOG_DIR_ENV = "DEVORG_LOG_DIR"

#: The store file inside the log folder: one record per line, in order.
STORE_FILENAME = "events.jsonl"

#: Where events are kept while the store cannot be written (LOG-R2).
KEPT_FILENAME = "kept.jsonl"

#: Who stands behind a fact (the field table's ``source`` values).
SOURCE_VALUES = frozenset({"dev-org", "engine", "operator"})

#: The refusal a writer raises under a test at the operator's place
#: (LOG-E6). Its text is fixed by the page and names no address.
OPERATOR_LOG_MESSAGE = (
    "error: a test may not write to the operator's log\n"
    "  why:  the log setting names the operator's store and folder\n"
    "  next: give the test a store and a state folder of its own"
)

_EVENT_ID = re.compile(r"^ev-[0-9a-f]{12}$")
_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_HEX40 = re.compile(r"^[0-9a-fA-F]{40}$")
_TASK_ID = re.compile(r"^t-GH-\d+$")
_ATTEMPT_ID = re.compile(r"^a-t-GH-\d+-[0-9a-f]{12}$")
_SESSION_ID = re.compile(r"^ses-[0-9a-f]{12}$")

#: The catalogue's event names: the closed list a writer may write.
EVENT_TYPES = frozenset(EVENT_CATALOGUE)

#: Envelope fields a tolerant reader recognises; anything else is kept
#: in ``LogRecord.extra`` and written back unchanged (LOG-R22).
_RECORD_FIELDS = frozenset(
    {
        "schema",
        "seq",
        "event_id",
        "event_type",
        "occurred_at",
        "recorded_at",
        "project",
        "issue",
        "attempt",
        "source",
        "claimed",
        "causation_id",
        "payload",
        "ids",
        "word",
        "text",
        "details",
    }
)

#: The internal names of the field table, in their order.
_ID_KEYS = ("task", "attempt", "session")

#: Payload fields that hold whole numbers (the type table).
_INT_FIELDS = frozenset(
    {
        "running_at_once",
        "attempt_minutes",
        "attempts",
        "of",
        "failures",
        "priority",
        "pr",
        "passed",
        "total",
        "files_changed",
        "commits",
        "kept_events",
        "tokens_in",
        "tokens_out",
        "tokens_per_s",
        "latency_ms",
    }
)

#: Payload fields that hold text, whole and uncut.
_STRING_FIELDS = frozenset(
    {
        "version",
        "title",
        "subject",
        "branch",
        "url",
        "asks",
        "answer_with",
        "text",
        "command",
        "error",
        "session",
        "engine",
        "model",
        "node",
        "started_by",
        "by",
        "ended_by",
        "reason",
        "kind",
        "rule",
        "stop_reason",
        "outcome",
        "cause",
        "board_state",
        "created_by",
        "source",
        "asked_event",
    }
)

#: Payload fields that hold text or null when it cannot be learned.
_STRING_OR_NONE_FIELDS = frozenset({"resumes", "next", "read_first", "was", "now", "request_id", "provider"})

#: Payload fields that hold a list of strings.
_LIST_OF_STR_FIELDS = frozenset({"files", "failed", "labels", "change"})

#: Payload fields that hold a list of issue numbers.
_LIST_OF_INT_FIELDS = frozenset({"waiting", "held_by", "running", "runs_on"})

#: Payload fields that hold a boolean, or null when unknown.
_BOOL_OR_NONE_FIELDS = frozenset({"draft", "engine_alive"})

#: How long the log may go without an event before the loop repeats ``idle`` (LOG-R7).
IDLE_REPEAT_S = 600

#: How long an attempt may go without a sign of life before one ``QUIET`` (LOG-R7).
QUIET_S = 600

#: The token boundaries of the ``used:`` line (LOG-R23): thousands, then millions.
_TOKENS_THOUSAND = 1_000
_TOKENS_MILLION = 1_000_000

#: The payload fields only the engine stated, per event (LOG-R6).
CLAIMED_FIELDS: dict[str, tuple[str, ...]] = {
    "work.edited": ("files",),
    "session.ended": ("used",),
    "issue.closed": ("used",),
    "delivery.finished": ("used",),
    # The model, provider, token counts and request id are the provider's
    # reply; latency and tokens per second are dev-org's own clock (LOG-R24).
    "session.usage": ("model", "provider", "tokens_in", "tokens_out", "request_id"),
}

#: The one event whose fact is the engine's own report (LOG-R6).
ENGINE_SOURCED = frozenset({"work.edited"})

#: The pause reasons and their words (the log page's code table).
PAUSE_WORDS: dict[str, str] = {
    "no_credit": "no credit at the model provider",
    "no_access": "the model provider refuses the key",
    "provider_limit": "the model provider's limit is reached",
    "github_unreachable": "GitHub cannot be reached",
}

#: The kinds in a ``removed`` or ``left_alone`` entry (the type table).
_REMOVED_KINDS = frozenset(
    {
        "worktree",
        "local_branch",
        "remote_branch",
        "tmux_window",
        "engine_process",
    }
)


class LogError(Exception):
    """The log store could not be read or written. The message names no address."""


class UnknownEventError(LogError):
    """A writer tried to write an event that is not in the closed catalogue."""


class InvalidRecordError(LogError):
    """A record does not carry the fields, names or payloads the page requires."""


class OperatorLogWriteRefusedError(LogError):
    """A test-running writer was pointed at the operator's log (LOG-R9)."""


def _words(event_type: str) -> tuple[str, ...]:
    """The words for people the catalogue gives one event."""
    spec = EVENT_CATALOGUE.get(event_type)
    if spec is None:
        return ()
    words = spec.get("words")
    return tuple(item for item in words if isinstance(item, str)) if isinstance(words, list) else ()


def _required(event_type: str) -> tuple[str, ...]:
    """The payload fields every record of one event carries."""
    spec = EVENT_CATALOGUE.get(event_type, {})
    required = spec.get("required_payload")
    return tuple(item for item in required if isinstance(item, str)) if isinstance(required, list) else ()


def _conditional(event_type: str) -> dict[str, tuple[str, ...]]:
    """The payload fields required only for one outcome, keyed by that outcome."""
    spec = EVENT_CATALOGUE.get(event_type, {})
    raw = spec.get("conditional_payload")
    if not isinstance(raw, dict):
        return {}
    return {
        outcome: tuple(item for item in fields if isinstance(item, str))
        for outcome, fields in cast("dict[str, object]", raw).items()
        if isinstance(outcome, str) and isinstance(fields, list)
    }


def word_for(event_type: str, payload: Mapping[str, object]) -> str:
    """The word for people one record carries, from the catalogue.

    An event outside the catalogue reads as ``unknown event`` (LOG-R3).
    The checks and finished events carry several words; the payload's
    outcome chooses between them.
    """
    words = _words(event_type)
    if event_type not in EVENT_CATALOGUE or not words:
        return "unknown event"
    outcome = payload.get("outcome")
    if event_type in {"checks.local", "pr.checks"}:
        chosen = "CHECKS FAILED" if outcome == "failed" else "checks passed"
        return chosen if chosen in words else words[0]
    if event_type == "delivery.finished" and isinstance(outcome, str):
        finished_word = {"partial": "PARTIAL", "failed": "FAILED", "stopped": "stopped"}.get(outcome)
        return finished_word if finished_word in words else words[0]
    return words[0]


def format_duration(seconds: int) -> str:
    """A duration for people: ``38s``, ``7m 42s`` or ``1h 05m`` (LOG-R16)."""
    if seconds < 60:  # noqa: PLR2004 - a minute is the unit boundary
        return f"{seconds}s"
    minutes, rest = divmod(seconds, 60)
    if minutes < 60:  # noqa: PLR2004 - an hour is the unit boundary
        return f"{minutes}m {rest:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


def format_tokens(total: int) -> str:
    """Every token of a turn or a sum, in and out together (LOG-R23).

    Under 1,000 the number itself; then whole thousands, rounded half up;
    from a million, millions with one decimal.
    """
    if total < _TOKENS_THOUSAND:
        return f"{total} tokens"
    if total < _TOKENS_MILLION:
        thousands = (Decimal(total) / _TOKENS_THOUSAND).quantize(Decimal(1), rounding=ROUND_HALF_UP)
        return f"{thousands}k tokens"
    millions = (Decimal(total) / _TOKENS_MILLION).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{millions}M tokens"


def format_money(totals: Mapping[str, Decimal]) -> str:
    """The money a sum holds, one part per currency (LOG-R23).

    Amounts in two currencies are never added: each currency is summed on
    its own and the parts read ``USD 0.12 and EUR 0.05``. Each amount is
    rounded half up to two decimals, once.
    """
    parts = []
    for currency in sorted(totals):
        amount = totals[currency].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        parts.append(f"{currency} {amount:.2f}")
    return " and ".join(parts)


def _used_int(report: Mapping[str, object], part: str) -> int | None:
    """One integer part of one engine's report, None when it did not report it."""
    value = report.get(part)
    return value if _is_int(value) else None


def _used_money(report: Mapping[str, object]) -> tuple[str, Decimal] | None:
    """The money part of one engine's report, None when it did not report it."""
    value = report.get("money")
    if not isinstance(value, Mapping):
        return None
    amount, currency = value.get("amount"), value.get("currency")
    if not isinstance(amount, str) or not isinstance(currency, str):
        return None
    try:
        return currency, Decimal(amount)
    except InvalidOperation:
        return None


def used_line(reports: Sequence[Mapping[str, object]]) -> str:
    """The text after ``used: `` over one or more engine reports (LOG-R23).

    What the engine used is shown as it reported it and never estimated.
    The sum is made from the exact numbers and rounded once. A part only
    some of the reports named reads ``at least``; a part none named reads
    ``unknown``; and when the engine reported none of the three, the whole
    line reads ``unknown``. One report is the report of one turn; several
    are the turns of one attempt or the attempts of one delivery.
    """
    parts: list[str] = []
    engine = _summed_ints(reports, "engine_s")
    if engine is None:
        parts.append("engine time unknown")
    else:
        total, whole = engine
        parts.append(format_duration(total) if whole else f"at least {format_duration(total)}")
    tokens = _summed_ints(reports, "tokens")
    if tokens is None:
        parts.append("tokens unknown")
    else:
        total, whole = tokens
        word = format_tokens(total)
        parts.append(word if whole else f"at least {word}")
    money = _summed_money(reports)
    if money is None:
        parts.append("money unknown")
    else:
        totals, whole = money
        word = format_money(totals)
        parts.append(word if whole else f"at least {word}")
    if all(part.endswith("unknown") for part in parts):
        return "unknown"
    return ", ".join(parts)


def usage_line(payload: Mapping[str, object]) -> str:
    """The text after ``usage: `` for one ``session.usage`` record (LOG-R24).

    What a call reported is shown as it reported it and never estimated:
    the provider's token counts and what dev-org's own clock measured as
    the call's speed and latency. A part a call did not report reads
    ``unknown``, never 0. The line reads, for example,
    ``92k tokens in, 8k out at 140 tok/s, in 2200 ms (claimed)``.
    """
    parts: list[str] = []
    tokens_in = _as_int(payload.get("tokens_in"))
    tokens_out = _as_int(payload.get("tokens_out"))
    if tokens_in is None:
        parts.append("tokens in unknown")
    else:
        parts.append(f"{format_tokens(tokens_in)} in")
    if tokens_out is None:
        parts.append("tokens out unknown")
    else:
        parts.append(f"{format_tokens(tokens_out)} out")
    speed = _as_int(payload.get("tokens_per_s"))
    if speed is None:
        parts.append("speed unknown")
    else:
        parts.append(f"{speed} tok/s")
    latency = _as_int(payload.get("latency_ms"))
    if latency is None:
        parts.append("latency unknown")
    else:
        parts.append(f"in {_ms(latency)}")
    provider = payload.get("provider")
    request_id = payload.get("request_id")
    if isinstance(provider, str) and isinstance(request_id, str):
        parts.append(f"({provider} request {request_id})")
    elif isinstance(provider, str):
        parts.append(f"({provider})")
    if all(part.endswith("unknown") for part in parts):
        return "unknown"
    return ", ".join(parts)


def _as_int(value: object) -> int | None:
    """One integer part of a record, ``None`` when it did not report one."""
    return value if _is_int(value) else None


def _ms(milliseconds: int) -> str:
    """A latency for people: ``420 ms``, ``1.5 s`` or ``2 s``."""
    if milliseconds < 1000:  # noqa: PLR2004 - a second is the unit boundary
        return f"{milliseconds} ms"
    seconds = Decimal(milliseconds) / 1000
    return f"{seconds.quantize(Decimal('0.1')).normalize()} s"


def _summed_ints(reports: Sequence[Mapping[str, object]], part: str) -> tuple[int, bool] | None:
    """The exact sum of one integer part, and whether every report named it."""
    named = [value for value in (_used_int(report, part) for report in reports) if value is not None]
    if not named:
        return None
    return sum(named), len(named) == len(reports)


def _summed_money(reports: Sequence[Mapping[str, object]]) -> tuple[dict[str, Decimal], bool] | None:
    """The exact sum per currency of one money part, and whether every report named it."""
    totals: dict[str, Decimal] = {}
    named = 0
    for report in reports:
        part = _used_money(report)
        if part is None:
            continue
        currency, amount = part
        named += 1
        totals[currency] = totals.get(currency, Decimal(0)) + amount
    if not named:
        return None
    return totals, named == len(reports)


def _numbers(numbers: Sequence[int]) -> str:
    """Issue numbers as people read them: ``#12`` or ``#12 and #13``."""
    named = [f"#{number}" for number in numbers]
    if not named:
        return "no issue"
    if len(named) == 1:
        return named[0]
    return f"{', '.join(named[:-1])} and {named[-1]}"


def pause_words(reason: str) -> str:
    """The words of one pause reason (the log page's code table)."""
    return PAUSE_WORDS.get(reason, reason)


def stop_words(reason: str) -> str:
    """The words of one stop reason (the log page's code table)."""
    return {"operator": "the operator asked", "lost": "ended without a stop request"}.get(reason, reason)


def idle_words(
    reason: str,
    *,
    waiting: Sequence[int] = (),
    held_by: Sequence[int] = (),
    running: Sequence[int] = (),
    paused: str | None = None,
) -> str:
    """The words of one idle reason (the log page's code table)."""
    if reason == "nothing_ready":
        return "no other issue is ready" if running else "no issue is ready"
    if reason == "files_overlap":
        return f"{_numbers(waiting)} wait: they share files with {_numbers(held_by)}"
    if reason == "at_limit":
        return f"{len(running)} deliveries are running"
    if reason == "paused":
        return f"paused: {pause_words(paused)}" if paused else "paused"
    return reason


def _format_ts(value: datetime) -> str:
    """One timestamp in the record's form: UTC, ``YYYY-MM-DDTHH:MM:SSZ``."""
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_timestamp(value: object) -> TypeGuard[str]:
    """Whether a value is a well-formed record timestamp."""
    if not isinstance(value, str) or _TIMESTAMP.match(value) is None:
        return False
    try:
        datetime(
            int(value[0:4]),
            int(value[5:7]),
            int(value[8:10]),
            int(value[11:13]),
            int(value[14:16]),
            int(value[17:19]),
            tzinfo=UTC,
        )
    except ValueError:
        return False
    return True


def _coerce_timestamp(value: object) -> str | None:
    """A timestamp as the record holds it, or None for a non-timestamp."""
    if isinstance(value, datetime):
        return _format_ts(value)
    return value if _is_timestamp(value) else None


def _invalid(message: str) -> NoReturn:
    """Refuse one record; the message names fields, never addresses."""
    raise InvalidRecordError(message) from None


def _unknown_event(event_type: str) -> NoReturn:
    """Refuse one event outside the closed catalogue (LOG-R3)."""
    message = f"cannot write unknown event {event_type!r}: it is not in the log catalogue"
    raise UnknownEventError(message) from None


def _log_fail(message: str) -> NoReturn:
    """Refuse one store operation; the message names no address (LOG-R9)."""
    raise LogError(message) from None


def _is_int(value: object) -> TypeGuard[int]:
    """Whether a value is a whole number (a boolean is not one)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _check_used(event_type: str, field_name: str, value: object) -> None:
    """Check a ``used`` payload: what the engine reported, part by part null."""
    if not isinstance(value, Mapping):
        _invalid(f"{event_type} payload field {field_name!r} must be the engine's report")
    unknown = sorted(set(value) - {"engine_s", "tokens", "money"})
    if unknown:
        _invalid(f"{event_type} payload field {field_name!r} has unknown part(s): {', '.join(unknown)}")
    for part in ("engine_s", "tokens"):
        if part in value and value[part] is not None and not _is_int(value[part]):
            _invalid(f"{event_type} payload field {field_name!r} part {part!r} must be an integer")
    money = value.get("money")
    if money is not None:
        if not isinstance(money, Mapping) or set(money) != {"amount", "currency"}:
            _invalid(f"{event_type} payload field {field_name!r} money must name amount and currency")
        if not all(isinstance(money[key], str) for key in ("amount", "currency")):
            _invalid(f"{event_type} payload field {field_name!r} money must hold text")


def _check_counted(event_type: str, field_name: str, value: object, parts: tuple[str, ...]) -> None:
    """Check a nested counted payload such as ``kept`` or ``criteria``."""
    if not isinstance(value, Mapping):
        _invalid(f"{event_type} payload field {field_name!r} must be an object")
    unknown = sorted(set(value) - set(parts))
    if unknown:
        _invalid(f"{event_type} payload field {field_name!r} has unknown part(s): {', '.join(unknown)}")
    for part in parts:
        if part not in value or not _is_int(value[part]):
            _invalid(f"{event_type} payload field {field_name!r} part {part!r} must be an integer")


def _check_removed(event_type: str, field_name: str, value: object) -> None:
    """Check a ``removed`` or ``left_alone`` list of what was taken away."""
    if not isinstance(value, Sequence) or isinstance(value, str):
        _invalid(f"{event_type} payload field {field_name!r} must be a list")
    for entry in value:
        if (
            not isinstance(entry, Mapping)
            or set(entry) != {"kind", "name"}
            or entry.get("kind") not in _REMOVED_KINDS
            or not isinstance(entry.get("name"), str)
        ):
            _invalid(f"{event_type} payload field {field_name!r} entries must name a kind and a name")


def _check_field_type(event_type: str, field_name: str, value: object) -> None:  # noqa: C901, PLR0912
    """Check one present payload value against the type table.

    A field dev-org could not learn is null and passes here; the shape
    of a learned value must be the type the page names. The few fields
    whose learned shape is itself the fact (``used``, ``detail``,
    ``criteria``) may not be null.
    """
    where = f"{event_type} payload field {field_name!r}"
    if field_name in {"used", "detail"}:
        if field_name == "used":
            _check_used(event_type, field_name, value)
        elif not isinstance(value, Mapping):
            _invalid(f"{where} must be an object")
        return
    if value is None:
        return
    if field_name in _INT_FIELDS or field_name.endswith("_s"):
        if not _is_int(value):
            _invalid(f"{where} must be whole seconds or an integer")
    elif field_name.endswith("_at") or field_name == "ends_by":
        if not _is_timestamp(value):
            _invalid(f"{where} must be a UTC time")
    elif field_name in {"commit", "merge_commit"}:
        if not isinstance(value, str) or _HEX40.match(value) is None:
            _invalid(f"{where} must be 40 hex digits")
    elif field_name in _STRING_FIELDS or field_name in _STRING_OR_NONE_FIELDS:
        if not isinstance(value, str):
            _invalid(f"{where} must be text")
        if field_name == "asked_event" and _EVENT_ID.match(value) is None:
            _invalid(f"{where} must name an event by its id")
    elif field_name in _LIST_OF_STR_FIELDS:
        if (
            not isinstance(value, Sequence)
            or isinstance(value, str)
            or not all(isinstance(item, str) for item in value)
        ):
            _invalid(f"{where} must be a list of strings")
    elif field_name in _LIST_OF_INT_FIELDS:
        if (
            not isinstance(value, Sequence)
            or isinstance(value, str)
            or not all(_is_int(item) for item in value)
        ):
            _invalid(f"{where} must be a list of issue numbers")
    elif field_name == "repeat":
        if not isinstance(value, bool):
            _invalid(f"{where} must be true or false")
    elif field_name in _BOOL_OR_NONE_FIELDS:
        if not isinstance(value, bool):
            _invalid(f"{where} must be true, false or null")
    elif field_name == "kept":
        _check_counted(event_type, field_name, value, ("commits", "uncommitted_files"))
    elif field_name == "criteria":
        _check_counted(event_type, field_name, value, ("met", "of"))
    elif field_name in {"removed", "left_alone"}:
        _check_removed(event_type, field_name, value)
    # A field with no named type is carried as the writer built it.


def _validate_payload(event_type: str, payload: Mapping[str, object]) -> None:
    """Check one payload against the catalogue: closed fields, present and typed."""
    if event_type not in EVENT_CATALOGUE:
        _unknown_event(event_type)
    outcome = payload.get("outcome")
    needed = list(_required(event_type))
    if isinstance(outcome, str):
        needed.extend(_conditional(event_type).get(outcome.upper(), ()))
    unknown = sorted(set(payload) - set(needed))
    if unknown:
        _invalid(f"{event_type} payload has field(s) the catalogue does not name: {', '.join(unknown)}")
    missing = [name for name in needed if name not in payload]
    if missing:
        _invalid(f"{event_type} payload is missing field(s): {', '.join(missing)}")
    for name, value in payload.items():
        _check_field_type(event_type, name, value)


def _claimed_fields(event_type: str, payload: Mapping[str, object]) -> set[str]:
    """The payload fields only the engine stated for one event (LOG-R6)."""
    fields = set(CLAIMED_FIELDS.get(event_type, ()))
    if event_type == "delivery.finished" and payload.get("outcome") == "partial":
        fields.add("criteria")
    return fields


def _validate_claims(record: LogRecord) -> None:
    """Check that a record claims exactly what only the engine stated (LOG-R6).

    ``claimed`` names every payload field the engine stated and no field
    dev-org checked itself, and a checked word is never written with the
    engine as its source. A word is written only after dev-org checked the
    fact at its source: the commit on the branch, GitHub's merge answer,
    the issue read back as closed.
    """
    expected = _claimed_fields(record.event_type, record.payload)
    claimed = set(record.claimed)
    if expected - claimed:
        _invalid(f"{record.event_type} must name in claimed: {', '.join(sorted(expected - claimed))}")
    if claimed - expected:
        _invalid(
            f"{record.event_type} has claimed field(s) dev-org checked itself: "
            f"{', '.join(sorted(claimed - expected))}"
        )
    if record.event_type in ENGINE_SOURCED:
        if record.source != "engine":
            _invalid(f"{record.event_type} is the engine's report; source must be 'engine'")
    elif record.source == "engine":
        _invalid(f"{record.event_type} is checked by dev-org; source cannot be 'engine'")


def _validate_envelope(record: LogRecord) -> None:  # noqa: C901, PLR0912
    """Check one record's envelope and payload for writing (the strict path)."""
    if record.schema != SCHEMA:
        _invalid(f"record schema must be {SCHEMA!r}")
    if _EVENT_ID.match(record.event_id) is None:
        _invalid("event_id must be 'ev-' and 12 hex digits")
    if not _is_timestamp(record.occurred_at):
        _invalid("occurred_at must be a UTC time")
    if record.recorded_at is not None and not _is_timestamp(record.recorded_at):
        _invalid("recorded_at must be a UTC time or null")
    if record.seq is not None and (not _is_int(record.seq) or record.seq < 1):
        _invalid("seq must be a number from 1 or null")
    if not isinstance(record.project, str) or not record.project.strip():
        _invalid("project must name the project as owner/name")
    if record.issue is not None and (not _is_int(record.issue) or record.issue < 1):
        _invalid("issue must be an issue number from 1 or null, never 0")
    if record.attempt is not None and (not _is_int(record.attempt) or record.attempt < 1):
        _invalid("attempt must be a number from 1 or null")
    if record.source not in SOURCE_VALUES:
        _invalid(f"source must be one of {', '.join(sorted(SOURCE_VALUES))}")
    if record.causation_id is not None and _EVENT_ID.match(record.causation_id) is None:
        _invalid("causation_id must name an event by its id or be null")
    unknown_claimed = [name for name in record.claimed if name not in record.payload]
    if unknown_claimed:
        _invalid(f"claimed field(s) not in the payload: {', '.join(unknown_claimed)}")
    _validate_ids(record.ids)
    if "(claimed)" in record.text:
        _invalid("text never holds (claimed); claimed names the payload fields")
    if not all(isinstance(item, str) for item in record.details):
        _invalid("details must be lines of text")
    _validate_payload(record.event_type, record.payload)
    _validate_claims(record)


def _validate_ids(ids: Mapping[str, object]) -> None:
    """Check the internal names a writer sets: the forms the field table names."""
    patterns = {"task": _TASK_ID, "attempt": _ATTEMPT_ID, "session": _SESSION_ID}
    unknown = sorted(set(ids) - set(_ID_KEYS))
    if unknown:
        _invalid(f"ids has name(s) the field table does not name: {', '.join(unknown)}")
    for key, value in ids.items():
        if value is None:
            continue
        pattern = patterns[key]
        if not isinstance(value, str) or pattern.match(value) is None:
            _invalid(f"ids field {key!r} does not have the form the field table names")


@dataclass(frozen=True)
class LogRecord:
    """One ``dev-org.event.v1`` record: one fact, in one order (LOG-R2, LOG-R4)."""

    schema: str
    seq: int | None
    event_id: str
    event_type: str
    occurred_at: str
    recorded_at: str | None
    project: str
    issue: int | None
    attempt: int | None
    source: str
    claimed: tuple[str, ...]
    causation_id: str | None
    payload: dict[str, object]
    ids: dict[str, object]
    word: str
    text: str
    details: tuple[str, ...]
    #: Fields a tolerant reader did not recognise, kept and written back (LOG-R22).
    extra: dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        """The record as one JSON object, in the field table's order."""
        data: dict[str, object] = {
            "schema": self.schema,
            "seq": self.seq,
            "event_id": self.event_id,
            "event_type": self.event_type,
            "occurred_at": self.occurred_at,
            "recorded_at": self.recorded_at,
            "project": self.project,
            "issue": self.issue,
            "attempt": self.attempt,
            "source": self.source,
            "claimed": list(self.claimed),
            "causation_id": self.causation_id,
            "payload": self.payload,
            "ids": self.ids,
            "word": self.word,
            "text": self.text,
            "details": list(self.details),
        }
        data.update(self.extra)
        return data

    def to_json_line(self) -> str:
        """The record as one line of JSON (what ``--json`` prints, LOG-R21)."""
        return json.dumps(self.to_dict(), ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> LogRecord:
        """Read one record the tolerant way: unknown is kept, never dropped (LOG-R22).

        A field, event or code this version does not know passes through
        unchanged. An unknown event reads with the word ``unknown event``
        and its name as the text (LOG-R3).
        """
        payload_raw = data.get("payload")
        payload = dict(payload_raw) if isinstance(payload_raw, Mapping) else {}
        ids_raw = data.get("ids")
        ids: dict[str, object] = dict.fromkeys(_ID_KEYS)
        if isinstance(ids_raw, Mapping):
            ids.update(cast("dict[str, object]", dict(ids_raw)))
        event_type_raw = data.get("event_type")
        event_type = event_type_raw if isinstance(event_type_raw, str) else ""
        word_raw = data.get("word")
        word = word_raw if isinstance(word_raw, str) and word_raw else word_for(event_type, payload)
        text_raw = data.get("text")
        if isinstance(text_raw, str) and text_raw:
            text = text_raw
        elif event_type in EVENT_CATALOGUE:
            text = ""
        else:
            text = event_type
        claimed_raw = data.get("claimed")
        claimed = (
            tuple(item for item in claimed_raw if isinstance(item, str))
            if isinstance(claimed_raw, Sequence) and not isinstance(claimed_raw, str)
            else ()
        )
        details_raw = data.get("details")
        details = (
            tuple(item for item in details_raw if isinstance(item, str))
            if isinstance(details_raw, Sequence) and not isinstance(details_raw, str)
            else ()
        )
        seq_raw = data.get("seq")
        issue_raw = data.get("issue")
        attempt_raw = data.get("attempt")
        event_id_raw = data.get("event_id")
        event_id = (
            event_id_raw
            if isinstance(event_id_raw, str) and _EVENT_ID.match(event_id_raw)
            else f"ev-{secrets.token_hex(6)}"
        )
        schema_raw = data.get("schema")
        source_raw = data.get("source")
        causation_raw = data.get("causation_id")
        project_raw = data.get("project")
        return cls(
            schema=schema_raw if isinstance(schema_raw, str) and schema_raw else SCHEMA,
            seq=seq_raw if _is_int(seq_raw) and seq_raw >= 1 else None,
            event_id=event_id,
            event_type=event_type,
            occurred_at=_coerce_timestamp(data.get("occurred_at")) or "",
            recorded_at=_coerce_timestamp(data.get("recorded_at")),
            project=project_raw if isinstance(project_raw, str) else "",
            issue=issue_raw if _is_int(issue_raw) and issue_raw >= 1 else None,
            attempt=attempt_raw if _is_int(attempt_raw) and attempt_raw >= 1 else None,
            source=source_raw if isinstance(source_raw, str) and source_raw else "dev-org",
            claimed=claimed,
            causation_id=causation_raw if isinstance(causation_raw, str) and causation_raw else None,
            payload=payload,
            ids=ids,
            word=word,
            text=text,
            details=details,
            extra={key: value for key, value in data.items() if key not in _RECORD_FIELDS},
        )


def validate_record(record: LogRecord) -> None:
    """Check a record for writing: catalogue, fields, names and payload (LOG-R2, LOG-R3)."""
    _validate_envelope(record)


def make_record(  # noqa: PLR0913 - one argument per record field a writer sets
    event_type: str,
    project: str,
    payload: Mapping[str, object],
    *,
    issue: int | None = None,
    attempt: int | None = None,
    source: str = "dev-org",
    occurred_at: datetime | str | None = None,
    claimed: Sequence[str] = (),
    causation_id: str | None = None,
    ids: Mapping[str, str | None] | None = None,
    word: str | None = None,
    text: str = "",
    details: Sequence[str] = (),
    event_id: str | None = None,
) -> LogRecord:
    """Build one record a writer may write, checked against the catalogue.

    The payload must carry every field the catalogue requires for the
    event; a field dev-org could not learn is present with value null.
    ``seq`` and ``recorded_at`` stay null until the store takes the
    record. An event outside the catalogue cannot be built.
    """
    if event_type not in EVENT_CATALOGUE:
        _unknown_event(event_type)
    resolved_ids: dict[str, object] = {
        "task": f"t-GH-{issue}" if issue is not None else None,
        "attempt": None,
        "session": None,
    }
    if ids is not None:
        resolved_ids.update(cast("dict[str, object]", dict(ids)))
    when = occurred_at if occurred_at is not None else datetime.now(UTC)
    occurred = _format_ts(when) if isinstance(when, datetime) else when
    payload_dict = dict(payload)
    record = LogRecord(
        schema=SCHEMA,
        seq=None,
        event_id=event_id or f"ev-{secrets.token_hex(6)}",
        event_type=event_type,
        occurred_at=occurred,
        recorded_at=None,
        project=project,
        issue=issue,
        attempt=attempt,
        source=source,
        claimed=tuple(claimed),
        causation_id=causation_id,
        payload=payload_dict,
        ids=resolved_ids,
        word=word if word is not None else word_for(event_type, payload_dict),
        text=text,
        details=tuple(details),
    )
    _validate_envelope(record)
    return record


#: The best-effort journaling of one ``session.usage`` event (LOG-R24).
#: The writer builds and stores the record but never lets a logging failure
#: reach the delivery, and never retries (A28, the #501/#502 measurement
#: pattern). A field the call did not report is ``None`` (unknown, never 0).
def journal_session_usage(  # noqa: PLR0913 - one argument per measured field the page carries
    store: FileLogStore,
    project: str,
    *,
    model: str | None,
    provider: str | None,
    tokens_in: int | None,
    tokens_out: int | None,
    latency_ms: int | None,
    request_id: str | None,
    issue: int | None = None,
    attempt: int | None = None,
    occurred_at: datetime | str | None = None,
) -> LogRecord | None:
    """Journal one measured ``session.usage`` per engine session (LOG-R24).

    Builds a record from the provider's own figures (``model``, ``provider``,
    ``tokens_in``, ``tokens_out``, ``request_id``) and dev-org's timing
    (``latency_ms``, from which ``tokens_per_s`` is measured), storing the
    record best-effort. The field a call did not report is recorded as
    unknown, never 0. A failure to store the record is swallowed and the
    function returns ``None``; it never raises, never slows or delays the
    delivery, and never retries. Returns the stored record when the event
    was journaled, else ``None``.
    """
    tokens_per_s = None
    if latency_ms is not None and latency_ms > 0:
        seconds = Decimal(latency_ms) / 1000
        total = 0
        whole = True
        if tokens_in is not None:
            total += tokens_in
        else:
            whole = False
        if tokens_out is not None:
            total += tokens_out
        else:
            whole = False
        if whole:
            tokens_per_s = int((Decimal(total) / seconds).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    payload: dict[str, object] = {
        "model": model,
        "provider": provider,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tokens_per_s": tokens_per_s,
        "latency_ms": latency_ms,
        "request_id": request_id,
    }
    text = f"{provider or 'unknown'} {model or 'unknown'}"
    try:
        record = make_record(
            "session.usage",
            project,
            payload,
            issue=issue,
            attempt=attempt,
            occurred_at=occurred_at,
            claimed=("model", "provider", "tokens_in", "tokens_out", "request_id"),
            text=text,
        )
        return store.append(record)
    except LogError, OSError, InvalidOperation:
        # Best-effort: a usage journaling failure never changes the delivery.
        return None


@dataclass(frozen=True)
class DeliveryDiff:
    """The measured size of one pull request's changes (t-GH-501).

    One part is ``None`` (unknown) when the gateway did not report it — never
    ``0``, so an absent figure is not misread as "no change" (LOG-R6's
    unknown-never-zero rule, the ``#501/#502`` measurement pattern).
    """

    files: int | None
    additions: int | None
    deletions: int | None


@dataclass(frozen=True)
class DeliveryWork:
    """The measured work of one delivery: its commits and the PR's diff (t-GH-501).

    ``commits`` is the number of distinct commits the attempt produced (read
    from the PR, not from ``task.progress`` poll rows) and ``diff`` the size
    of the resulting PR read from the gateway. A measure the gateway did not
    return is ``None`` (unknown, never 0). This is the plain-data contract the
    loop records on ``loop.delivered`` and the flow view reads back, so core
    and reader share one shape without importing the gateway (ADR-DEV-012).
    """

    commits: int | None = None
    diff: DeliveryDiff | None = None

    def to_dict(self) -> dict[str, object]:
        """The work as a JSON-ready object, for the ``loop.delivered`` payload."""
        data: dict[str, object] = {"commits": self.commits}
        if self.diff is not None:
            data["diff"] = {
                "files": self.diff.files,
                "additions": self.diff.additions,
                "deletions": self.diff.deletions,
            }
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, object] | None) -> DeliveryWork:
        """The work read from a payload, tolerantly (unknown becomes None)."""
        if not isinstance(data, Mapping):
            return cls(commits=None, diff=None)
        commits = data.get("commits")
        diff_raw = data.get("diff")
        diff: DeliveryDiff | None = None
        if isinstance(diff_raw, Mapping):
            diff = DeliveryDiff(
                files=_as_int(diff_raw.get("files")),
                additions=_as_int(diff_raw.get("additions")),
                deletions=_as_int(diff_raw.get("deletions")),
            )
        return cls(commits=_as_int(commits), diff=diff)


def measure_delivery_work(
    reader: Callable[..., DeliveryWork],
    *args: object,
) -> DeliveryWork:
    """Measure one delivery's work through a caller-wired reader, best-effort.

    ``reader`` is the caller's closure over the concrete gateway (ADR-DEV-012:
    core knows only the measurement shape, never an adapter). It must return a
    :class:`DeliveryWork`. Any exception from the reader — an unreadable
    gateway, an unavailable installation, an unreachable PR — is swallowed and
    the work is reported all-unknown, exactly the ``#501/#502`` measurement
    pattern (A28): a measurement failure never fails or delays the delivery,
    never retries, and never guesses a figure. A delivery with nothing
    measured reads ``commits unknown; diff unknown`` in the view, never 0.
    """
    try:
        work = reader(*args)
        if isinstance(work, DeliveryWork):
            return work
    except LogError, OSError, RuntimeError, ValueError:
        pass
    return DeliveryWork(commits=None, diff=None)


def delivery_work_line(work: DeliveryWork | None) -> str:
    """The ``delivery.work`` words for people, from a measured or empty work.

    Reads, for example, ``2 commits, 5 files +120/-30``. A part the gateway
    did not report reads ``unknown`` (LOG-R6), never 0, and a delivery with
    nothing measured reads ``work unknown`` rather than a fabricated zero.
    """
    if work is None:
        return "work unknown"
    commits = work.commits
    diff = work.diff
    if commits is None and (
        diff is None or all(getattr(diff, p) is None for p in ("files", "additions", "deletions"))
    ):
        return "work unknown"
    parts: list[str] = []
    if commits is not None:
        parts.append(f"{commits} commit{'s' if commits != 1 else ''}")
    if diff is not None and diff.files is not None:
        parts.append(f"{diff.files} file{'s' if diff.files != 1 else ''}")
    additions = diff.additions if diff is not None else None
    deletions = diff.deletions if diff is not None else None
    if additions is not None and deletions is not None:
        parts.append(f"+{additions}/-{deletions}")
    elif additions is not None:
        parts.append(f"+{additions}")
    elif deletions is not None:
        parts.append(f"-{deletions}")
    return ", ".join(parts)


def operator_place(env: Mapping[str, str] | None = None) -> Path:
    """The operator's log folder: the default when no setting names a place.

    It is fixed by the home folder, not by the log setting or by
    ``XDG_STATE_HOME`` (a test moves those, and the refusal of LOG-R9 must
    keep naming the real place). Only ``DEVORG_STATE_DIR`` moves it (#647):
    a delivery attempt's checks run with their own dev-org home, and there
    the attempt's sandbox is the whole of dev-org's world.
    """
    del env  # the operator's place is fixed by the home folder, not the setting
    named = os.environ.get(forms.STATE_DIR_ENV, "").strip()
    if named:
        return forms.log_dir(Path(named).expanduser())
    return Path.home() / ".local" / "state" / "dev-org" / "log"


def _torn_tail_decode(data: bytes) -> str:
    """One trace's text with a torn tail decoded leniently (LOG-R32).

    A kill mid-append can split one multibyte character across the tail. The
    good prefix — every complete line, up to the last newline — decodes
    strictly, and only the final fragment without a trailing newline is
    decoded with replacement, so a torn tail never reads as a corrupt
    mid-file line. When the good prefix itself does not decode, the text is
    genuinely corrupt and the underlying :class:`UnicodeDecodeError` stands.
    """
    if data.endswith(b"\n"):
        return data.decode("utf-8", errors="strict")
    newline_at = data.rfind(b"\n")
    if newline_at == -1:
        return data.decode("utf-8", errors="replace")
    head = data[: newline_at + 1].decode("utf-8", errors="strict")
    tail = data[newline_at + 1 :].decode("utf-8", errors="replace")
    return head + tail


class FileLogStore:
    """The log store on disk: one file, numbered as events arrive (LOG-R4).

    The store file holds one record per line. ``append`` validates the
    record against the catalogue, numbers it with the next ``seq`` and
    stamps ``recorded_at``; reads come back oldest first. When the store
    file cannot be written, the event is kept in ``kept.jsonl`` in the
    same shape instead (LOG-R2).

    The store survives a torn write (LOG-R32, t-GH-440). ``append`` writes
    the whole line in one ``write``, so a kill either leaves the record or
    leaves at most a partial line with no trailing newline at the tail;
    and before writing it first heals any such torn tail a previous kill
    left, so the trace always ends with a whole, parseable line. A reader
    that meets a torn tail in a file it reads skips it once (reading only,
    never removing it), fills :attr:`torn_tail_dropped`, and goes on.
    """

    def __init__(
        self,
        place: str | Path | None = None,
        *,
        under_test: bool | None = None,
        env: Mapping[str, str] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Bind the store to ``place``, the one setting, or the operator default.

        ``clock`` is the program's time source (the GEN-R44 clock seam):
        when given, the store stamps ``recorded_at`` from it and never
        reads the real clock, so a test that moves the clock moves every
        time the store writes. With no clock, the store stamps the real
        time, as it always has.
        """
        env_map = os.environ if env is None else env
        configured = str(place) if place is not None else env_map.get(LOG_DIR_ENV)
        self.place = Path(configured).expanduser() if configured else operator_place()
        self._under_test = ("PYTEST_CURRENT_TEST" in env_map) if under_test is None else under_test
        self._clock = clock
        #: Whether the most recent read of a trace file skipped a torn tail.
        self.torn_tail_dropped = False

    @property
    def store_path(self) -> Path:
        """The file every written event reaches."""
        return self.place / STORE_FILENAME

    @property
    def kept_path(self) -> Path:
        """The file events are kept in while the store cannot be written."""
        return self.place / KEPT_FILENAME

    def append(self, record: LogRecord) -> LogRecord:
        """Validate and store one record; the store numbers it as it arrives.

        Returns the stored record with its ``seq`` and ``recorded_at``.
        While the store cannot be written, the event is kept instead,
        with both null, and that kept record is returned (LOG-R2).
        """
        self._refuse_operator_place_under_test()
        _validate_envelope(record)
        try:
            return self._write_to_store(record)
        except OSError:
            kept = dataclasses.replace(record, seq=None, recorded_at=None)
            try:
                self._append_line(self.kept_path, kept)
            except OSError:
                _log_fail("the log store cannot be written and the kept copy cannot be written either")
            return kept

    def read_all(self) -> list[LogRecord]:
        """Every stored record, oldest first and newest last, in ``seq`` order.

        ``torn_tail_dropped`` is reset to False before the read and set True
        when the read skipped a torn tail (LOG-R32), so the caller warns once.
        """
        self.torn_tail_dropped = False
        records = self._read_records(self.store_path)
        records.sort(key=lambda record: (record.seq is None, record.seq or 0))
        return records

    def kept_records(self) -> list[LogRecord]:
        """Every kept record, in the order the events were kept."""
        return self._read_records(self.kept_path)

    def flush_kept(self) -> int:
        """Write kept events to the store in order, then empty the kept file.

        Returns how many kept events were written. Writing stops at the
        first event the store still refuses; it and the rest stay kept.
        """
        self._refuse_operator_place_under_test()
        kept = self.kept_records()
        written = 0
        for record in kept:
            try:
                _validate_envelope(record)
                self._write_to_store(record)
            except LogError, OSError:
                break
            written += 1
        remaining = kept[written:]
        try:
            self.place.mkdir(parents=True, exist_ok=True)
            self.kept_path.write_text(
                "".join(f"{record.to_json_line()}\n" for record in remaining),
                encoding="utf-8",
            )
        except OSError:
            _log_fail("the kept events cannot be rewritten after a flush")
        return written

    def _refuse_operator_place_under_test(self) -> None:
        """Refuse a test-running writer at the operator's place (LOG-R9, LOG-E6)."""
        if not self._under_test:
            return
        operator = operator_place()
        if self.place.resolve(strict=False) == operator.resolve(strict=False):
            raise OperatorLogWriteRefusedError(OPERATOR_LOG_MESSAGE)
        if self.store_path.resolve(strict=False) == (operator / STORE_FILENAME).resolve(strict=False):
            raise OperatorLogWriteRefusedError(OPERATOR_LOG_MESSAGE)
        if self.kept_path.resolve(strict=False) == (operator / KEPT_FILENAME).resolve(strict=False):
            raise OperatorLogWriteRefusedError(OPERATOR_LOG_MESSAGE)

    def _stamp(self) -> str:
        """When a record reaches the store: the clock's time, or the real one."""
        if self._clock is not None:
            return _format_ts(self._clock())
        return _format_ts(datetime.now(UTC))

    def _write_to_store(self, record: LogRecord) -> LogRecord:
        """Append one record to the store file, numbered as it arrives (LOG-R32).

        The whole line is written in one ``write`` syscall while holding the
        exclusive lock, so a kill either leaves the record whole or leaves at
        most a torn tail — a partial line with no trailing newline. Before
        writing, that torn tail (the fragment a previous kill left) is healed
        off, so the trace always ends with a whole, parseable line: the next
        reader never meets the fragment as a corrupt line in the middle.
        """
        self.place.mkdir(parents=True, exist_ok=True)
        with self.store_path.open("a+b") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            handle.seek(0)
            existing = handle.read()
            # The valid prefix ends at the last complete line. A final fragment
            # with no trailing newline is a torn tail and is dropped before the
            # next write, so it never becomes a corrupt interior line (LOG-R32).
            trimmed = self._torn_tail_prefix(existing)
            if len(trimmed) != len(existing):
                handle.truncate(len(trimmed))
            data, _torn = self._parse_trace(trimmed.decode("utf-8", errors="strict"))
            seq = 1
            for item in data:
                value = item.get("seq")
                if _is_int(value) and value >= 1:
                    seq = max(seq, value + 1)
            stored = dataclasses.replace(record, seq=seq, recorded_at=self._stamp())
            line = f"{stored.to_json_line()}\n".encode()
            # One write syscall: a kill either completes the line or leaves a
            # torn tail that the next writer heals and a reader skips (LOG-R32).
            os.write(handle.fileno(), line)
            handle.flush()
            return stored

    @staticmethod
    def _torn_tail_prefix(data: bytes) -> bytes:
        """The bytes of a trace up to and including its last complete line.

        A file written by appends ends in a newline; a final fragment without
        one is a torn tail a kill left (LOG-R32) and is cut away. The good
        prefix ends in a newline (or is empty), so it holds only whole lines.
        """
        if not data or data.endswith(b"\n"):
            return data
        newline_at = data.rfind(b"\n")
        return data[: newline_at + 1] if newline_at != -1 else b""

    def _append_line(self, path: Path, record: LogRecord) -> None:
        """Append one record to a kept-events file."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            handle.write(f"{record.to_json_line()}\n")

    def _read_records(self, path: Path) -> list[LogRecord]:
        """Every record in one log file; a torn tail is skipped, not a gap (LOG-R32).

        A line in the middle that cannot be read is a corrupt store (LOG-R8)
        and is an error, not a gap. Only a torn tail — a final line with no
        trailing newline that cannot be read — is skipped, and the store fills
        :attr:`torn_tail_dropped` so the reader can warn once and go on.
        """
        if not path.exists():
            return []
        try:
            raw = path.read_bytes()
        except OSError:
            _log_fail("the log store cannot be read")
        try:
            text = _torn_tail_decode(raw)
        except UnicodeDecodeError:
            _log_fail("the log store holds a line that cannot be read")
        data, torn = self._parse_trace(text)
        if torn:
            self.torn_tail_dropped = True
        return [LogRecord.from_dict(item) for item in data]

    def _parse_trace(self, raw: str) -> tuple[list[dict[str, object]], bool]:
        """Split one trace's text into its record data dicts, tolerating a torn tail.

        A torn tail — a final line that cannot be read where the text does not
        end in a newline — is dropped and reported as the second item. Any
        other line that cannot be read is a corrupt store and raises
        :class:`LogError` (LOG-R8). Blank lines are skipped.
        """
        ends_clean = raw.endswith("\n")
        lines = raw.splitlines()
        last_nonblank = next(
            (index for index in range(len(lines) - 1, -1, -1) if lines[index].strip()),
            -1,
        )
        records: list[dict[str, object]] = []
        torn = False
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            try:
                data = json.loads(line)
            except ValueError:
                if index != last_nonblank or ends_clean:
                    _log_fail("the log store holds a line that cannot be read")
                torn = True
                continue
            if not isinstance(data, dict):
                if index != last_nonblank or ends_clean:
                    _log_fail("the log store holds a line that cannot be read")
                torn = True
                continue
            records.append(data)
        return records, torn


class LoopLog:
    """The loop's own writer: every start it opens, it closes (LOG-R5, R6, R7).

    The log is append-only, so "closing" a start means writing its end next
    and never writing anything for it again: an attempt's end closes its
    open ``QUIET`` (no "back" line is written), and ``loop stopped`` closes
    an open ``LOOP PAUSED``. :meth:`recover` writes the ends a dead loop
    left behind, with the cause and the last event time, before a new loop
    starts (DEL-E15).

    Silence is an event (:meth:`idle`): the first look that starts nothing
    writes ``idle`` with the reason, a changed reason rewrites it, and ten
    minutes without any event write it again with ``repeat`` true. A
    running attempt with no sign of life for ten minutes gets one
    ``QUIET`` (:meth:`quiet`), from dev-org's own clock.

    The writer is core policy: it knows the record contract and the loop's
    lifecycle, never an engine or a board adapter. The clock is injectable
    so the 10-minute rules are proven without waiting.
    """

    def __init__(
        self,
        store: FileLogStore,
        project: str,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Bind the writer to one store, one project and one clock."""
        self.store = store
        self.project = project
        self._clock = clock or (lambda: datetime.now(UTC))
        self._start: LogRecord | None = None
        self._started_at: datetime | None = None
        self._pause: LogRecord | None = None
        self._paused_at: datetime | None = None
        self._last_event_at: datetime | None = None
        self._last_idle_words: str | None = None
        #: Attempt number -> issue number, for every attempt still running.
        self._attempts: dict[int, int] = {}
        #: Attempt number -> the one QUIET written for its current silence.
        self._quiet: dict[int, LogRecord] = {}

    @property
    def open_start(self) -> LogRecord | None:
        """The ``loop started`` record this writer has not ended, if any."""
        return self._start

    @property
    def open_pause(self) -> LogRecord | None:
        """The ``LOOP PAUSED`` record this writer has not ended, if any."""
        return self._pause

    @property
    def open_quiets(self) -> dict[int, LogRecord]:
        """The ``QUIET`` records still open, by attempt number."""
        return dict(self._quiet)

    @property
    def running_issues(self) -> list[int]:
        """The issues of the attempts still running, in attempt order."""
        return sorted(self._attempts.values())

    def _now(self) -> datetime:
        """The writer's one clock."""
        return self._clock()

    @staticmethod
    def _at(record: LogRecord) -> datetime:
        """A record's ``occurred_at`` as a datetime."""
        return datetime.fromisoformat(record.occurred_at)

    def _write(self, record: LogRecord) -> LogRecord:
        """Store one record and remember when the log last heard anything."""
        stored = self.store.append(record)
        self._last_event_at = self._at(stored)
        return stored

    def _newest_event_at(self) -> datetime | None:
        """The newest event in the whole log, whoever wrote it (LOG-R7)."""
        records = self.store.read_all()
        if not records:
            return None
        return max(self._at(record) for record in records)

    def recover(self) -> list[LogRecord]:  # noqa: C901 - one pass over the store's start and end records
        """Write the ends a lost loop never wrote, before this one starts (LOG-R5).

        Reads the store for a start or a pause with no end after it and
        writes one ``loop stopped`` with reason ``lost`` that closes both,
        naming the last event and the attempts that run on. Returns the
        records written; none when every start already has its end.
        """
        records = self.store.read_all()
        if not records:
            return []
        open_start: LogRecord | None = None
        open_pause: LogRecord | None = None
        running: list[int] = []
        for record in records:
            if record.event_type == "loop.started":
                open_start, open_pause, running = record, None, []
            elif record.event_type == "loop.stopped":
                open_start, open_pause, running = None, None, []
            elif record.event_type == "loop.paused":
                open_pause = record
            elif record.event_type == "loop.resumed":
                open_pause = None
            elif record.event_type == "delivery.started" and record.issue is not None:
                if record.issue not in running:
                    running.append(record.issue)
            elif (
                record.event_type in {"delivery.finished", "pr.merged", "issue.closed"}
                and record.issue is not None
            ):
                running = [issue for issue in running if issue != record.issue]
        if open_start is None and open_pause is None:
            return []
        stopped = make_record(
            "loop.stopped",
            self.project,
            {
                "reason": "lost",
                "ran_s": None,
                "last_event_at": records[-1].occurred_at,
                "runs_on": running,
            },
            occurred_at=self._now(),
            causation_id=open_start.event_id if open_start is not None else None,
            text=stop_words("lost"),
        )
        return [self._write(stopped)]

    def started(  # noqa: PLR0913 - one argument per payload field the page requires
        self,
        *,
        version: str | None = None,
        interval_s: int | None = None,
        running_at_once: int | None = None,
        attempt_minutes: int | None = None,
        attempts: int | None = None,
        started_by: str = "dev-org",
        recovered: bool = False,
    ) -> LogRecord:
        """Write ``loop started`` and keep it open until :meth:`stopped` (LOG-R5)."""
        if self._start is not None:
            _log_fail("the loop is already started in this writer")
        text = f"version {version}" if version else ""
        if recovered:
            text = f"{text}; started again by dev-org" if text else "started again by dev-org"
        record = make_record(
            "loop.started",
            self.project,
            {
                "version": version,
                "interval_s": interval_s,
                "running_at_once": running_at_once,
                "attempt_minutes": attempt_minutes,
                "attempts": attempts,
                "started_by": started_by,
            },
            occurred_at=self._now(),
            text=text,
        )
        stored = self._write(record)
        self._start = stored
        self._started_at = self._at(stored)
        return stored

    def idle(
        self,
        *,
        reason: str,
        waiting: Sequence[int] = (),
        held_by: Sequence[int] = (),
        running: Sequence[int] = (),
    ) -> LogRecord | None:
        """Write ``idle`` when the reason is new or the log is silent for 10 minutes.

        The first look that starts nothing writes it; a changed reason
        rewrites it; and when no event has reached the log for ten minutes
        it is written again with ``repeat`` true (LOG-R7). Returns the
        record written, or None when this look changes nothing.
        """
        paused = str(self._pause.payload.get("reason")) if self._pause is not None else None
        words = idle_words(reason, waiting=waiting, held_by=held_by, running=running, paused=paused)
        repeat = False
        if self._last_idle_words is not None and words == self._last_idle_words:
            silent = (
                (self._now() - self._last_event_at).total_seconds() if self._last_event_at is not None else 0
            )
            if silent < IDLE_REPEAT_S:
                return None
            # Another writer may have spoken since this one's last event:
            # the repeat is about the log, not about this writer (LOG-R7).
            newest = self._newest_event_at()
            if newest is not None and (self._last_event_at is None or newest > self._last_event_at):
                self._last_event_at = newest
                return None
            repeat = True
        record = make_record(
            "loop.idle",
            self.project,
            {
                "reason": reason,
                "waiting": list(waiting),
                "held_by": list(held_by),
                "running": list(running),
                "repeat": repeat,
            },
            occurred_at=self._now(),
            text=words,
        )
        stored = self._write(record)
        self._last_idle_words = words
        return stored

    def edited(
        self,
        *,
        issue: int,
        change: Sequence[str],
        by: str,
        next: str,  # noqa: A002 - the log page's field name
    ) -> LogRecord:
        """Write one ``issue.edited`` line: an attempt keeps its text (BOARD-R42).

        The payload carries the three fields the log page requires: what
        changed, who changed it, and what the next attempt does.
        """
        record = make_record(
            "issue.edited",
            self.project,
            {"change": list(change), "by": by, "next": next},
            occurred_at=self._now(),
            issue=issue,
        )
        return self._write(record)

    def paused(self, *, reason: str, resumes: str | None = None) -> LogRecord | None:
        """Write ``LOOP PAUSED`` once; it stays open until resumed or stopped (LOG-R5).

        A pause is one state, not a stream of lines: while one is open no
        second is written, and its reason does not change.
        """
        if self._pause is not None:
            return None
        record = make_record(
            "loop.paused",
            self.project,
            {"reason": reason, "resumes": resumes},
            occurred_at=self._now(),
            text=pause_words(reason),
        )
        stored = self._write(record)
        self._pause = stored
        self._paused_at = self._at(stored)
        return stored

    def resumed(self, *, by: str = "operator") -> LogRecord | None:
        """Write ``loop resumed`` and close the open pause; None when none is open."""
        if self._pause is None:
            return None
        paused_s = (
            int((self._now() - self._paused_at).total_seconds()) if self._paused_at is not None else None
        )
        record = make_record(
            "loop.resumed",
            self.project,
            {"paused_s": paused_s, "by": by},
            occurred_at=self._now(),
            causation_id=self._pause.event_id,
            text=f"after {format_duration(paused_s)}" if paused_s is not None else "",
        )
        stored = self._write(record)
        self._pause = None
        self._paused_at = None
        return stored

    def stopped(self, *, reason: str = "operator", runs_on: Sequence[int] = ()) -> LogRecord:
        """Write ``loop stopped``, closing the open start and any open pause (LOG-R5).

        ``runs_on`` names the attempts that keep running after the stop:
        the loop's end does not cut them, and their lines follow it.
        """
        if self._start is None:
            _log_fail("no loop start is open to end")
        ran_s = (
            int((self._now() - self._started_at).total_seconds()) if self._started_at is not None else None
        )
        last_event_at = self._last_event_at or self._now()
        record = make_record(
            "loop.stopped",
            self.project,
            {
                "reason": reason,
                "ran_s": ran_s,
                "last_event_at": _format_ts(last_event_at),
                "runs_on": list(runs_on),
            },
            occurred_at=self._now(),
            causation_id=self._start.event_id,
            text=stop_words(reason),
            details=[f"ran {format_duration(ran_s)}"] if ran_s is not None else [],
        )
        stored = self._write(record)
        self._start = None
        self._started_at = None
        # loop stopped closes an open LOOP PAUSED: no resumed line follows it.
        self._pause = None
        self._paused_at = None
        return stored

    def attempt_running(self, *, issue: int, attempt: int) -> None:
        """Note an attempt that runs, so idle and stop can name it (LOG-R5)."""
        self._attempts[attempt] = issue

    def attempt_ended(self, *, attempt: int, end_id: str | None = None) -> LogRecord | None:
        """Close an attempt's open QUIET; the end never names QUIET as its cause.

        Returns the ``QUIET`` record it closed, or None. ``end_id`` is the
        event id of the attempt's end, checked against the open ``QUIET``
        so an end can never be written as caused by the quiet it ends
        (LOG-R5 and the field table's ``causation_id``).
        """
        quiet = self._quiet.get(attempt)
        if quiet is not None and end_id == quiet.event_id:
            _invalid("an attempt's end never names QUIET as its cause")
        self._quiet.pop(attempt, None)
        self._attempts.pop(attempt, None)
        return quiet

    def quiet(
        self,
        *,
        attempt: int,
        last_sign_at: datetime,
        engine_alive: bool | None,
        ends_by: datetime | None,
    ) -> LogRecord | None:
        """Write one ``QUIET`` for a silent attempt, and never a second (LOG-R7).

        Only an attempt this writer knows is running can be quiet, only
        after ten minutes without a sign of life, and only once per
        silence: the attempt's next line ends it (LOG-R5).
        """
        issue = self._attempts.get(attempt)
        if issue is None or attempt in self._quiet:
            return None
        silent_s = int((self._now() - last_sign_at).total_seconds())
        if silent_s < QUIET_S:
            return None
        record = make_record(
            "delivery.quiet",
            self.project,
            {
                "silent_s": silent_s,
                "last_sign_at": _format_ts(last_sign_at),
                "engine_alive": engine_alive,
                "ends_by": _format_ts(ends_by) if ends_by is not None else None,
            },
            issue=issue,
            attempt=attempt,
            occurred_at=self._now(),
            text=f"no sign of life for {format_duration(silent_s)}",
        )
        stored = self._write(record)
        self._quiet[attempt] = stored
        return stored


__all__ = [
    "CLAIMED_FIELDS",
    "ENGINE_SOURCED",
    "EVENT_TYPES",
    "IDLE_REPEAT_S",
    "KEPT_FILENAME",
    "LOG_DIR_ENV",
    "OPERATOR_LOG_MESSAGE",
    "PAUSE_WORDS",
    "QUIET_S",
    "SCHEMA",
    "SOURCE_VALUES",
    "STORE_FILENAME",
    "DeliveryDiff",
    "DeliveryWork",
    "FileLogStore",
    "InvalidRecordError",
    "LogError",
    "LogRecord",
    "LoopLog",
    "OperatorLogWriteRefusedError",
    "UnknownEventError",
    "delivery_work_line",
    "format_duration",
    "format_money",
    "format_tokens",
    "idle_words",
    "journal_session_usage",
    "make_record",
    "measure_delivery_work",
    "operator_place",
    "pause_words",
    "stop_words",
    "usage_line",
    "used_line",
    "validate_record",
    "word_for",
]
