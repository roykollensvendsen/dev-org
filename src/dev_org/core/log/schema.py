"""The journal's record schema: one shape, one closed catalogue (LOG-R2, LOG-R3).

:class:`LogRecord` is the one ``dev-org.event.v1`` shape, with the fields,
names and required payloads of the field table on the log page. A writer
builds a record with :func:`make_record`, which checks the event against the
closed catalogue (:mod:`dev_org.core.log_catalogue`) and its required
payload. Readers are the tolerant side (LOG-R22): :meth:`LogRecord.from_dict`
keeps a field, an event or a code it does not know. The words of the log
page's code tables (pause, stop and idle reasons) live here too.
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import NoReturn, TypeGuard, cast

from dev_org.core.log.payload_fields import (
    BOOL_OR_NONE_FIELDS,
    INT_FIELDS,
    LIST_OF_INT_FIELDS,
    LIST_OF_STR_FIELDS,
    STRING_FIELDS,
    STRING_OR_NONE_FIELDS,
)
from dev_org.core.log_catalogue import EVENT_CATALOGUE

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

#: How long the log may go without an event before the loop repeats ``idle`` (LOG-R7).
IDLE_REPEAT_S = 600

#: How long an attempt may go without a sign of life before one ``QUIET`` (LOG-R7).
QUIET_S = 600


#: The payload fields only the engine stated, per event (LOG-R6).
CLAIMED_FIELDS: dict[str, tuple[str, ...]] = {
    "work.edited": ("files",),
    "session.ended": ("used",),
    "issue.closed": ("used",),
    "delivery.finished": ("used",),
    # The model, provider, token counts and request id are the provider's
    # reply; latency and tokens per second are dev-org's own clock (LOG-R24).
    "session.usage": ("model", "provider", "tokens_in", "tokens_out", "request_id"),
    "session.engine_error": ("error",),  # the provider's own words (LOG-R25)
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
        if value.get(part) is not None and not _is_int(value[part]):
            _invalid(f"{event_type} payload field {field_name!r} part {part!r} must be an integer")
    _check_money(event_type, field_name, value.get("money"))


def _check_money(event_type: str, field_name: str, money: object) -> None:
    """Check the ``money`` part of a ``used`` payload: null, or amount and currency as text."""
    if money is None:
        return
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


def _where(event_type: str, field_name: str) -> str:
    """How a refusal names one payload field."""
    return f"{event_type} payload field {field_name!r}"


def _check_object(event_type: str, field_name: str, value: object) -> None:
    """Check a value that must be a JSON object."""
    if not isinstance(value, Mapping):
        _invalid(f"{_where(event_type, field_name)} must be an object")


def _check_int(event_type: str, field_name: str, value: object) -> None:
    """Check a whole number: seconds or a count."""
    if not _is_int(value):
        _invalid(f"{_where(event_type, field_name)} must be whole seconds or an integer")


def _check_time(event_type: str, field_name: str, value: object) -> None:
    """Check a UTC time in the record's form."""
    if not _is_timestamp(value):
        _invalid(f"{_where(event_type, field_name)} must be a UTC time")


def _check_commit(event_type: str, field_name: str, value: object) -> None:
    """Check a commit named by its 40 hex digits."""
    if not isinstance(value, str) or _HEX40.match(value) is None:
        _invalid(f"{_where(event_type, field_name)} must be 40 hex digits")


def _check_text(event_type: str, field_name: str, value: object) -> None:
    """Check a value that must be text."""
    if not isinstance(value, str):
        _invalid(f"{_where(event_type, field_name)} must be text")


def _check_event_ref(event_type: str, field_name: str, value: object) -> None:
    """Check text that names an event by its id."""
    _check_text(event_type, field_name, value)
    if _EVENT_ID.match(cast("str", value)) is None:
        _invalid(f"{_where(event_type, field_name)} must name an event by its id")


def _is_list_of(value: object, item_check: Callable[[object], bool]) -> bool:
    """Whether a value is a list (not text) whose every item passes one check."""
    if not isinstance(value, Sequence) or isinstance(value, str):
        return False
    return all(item_check(item) for item in value)


def _check_str_list(event_type: str, field_name: str, value: object) -> None:
    """Check a list of strings."""
    if not _is_list_of(value, lambda item: isinstance(item, str)):
        _invalid(f"{_where(event_type, field_name)} must be a list of strings")


def _check_int_list(event_type: str, field_name: str, value: object) -> None:
    """Check a list of issue numbers."""
    if not _is_list_of(value, _is_int):
        _invalid(f"{_where(event_type, field_name)} must be a list of issue numbers")


def _check_flag(event_type: str, field_name: str, value: object) -> None:
    """Check a value that is always true or false."""
    if not isinstance(value, bool):
        _invalid(f"{_where(event_type, field_name)} must be true or false")


def _check_bool_or_none(event_type: str, field_name: str, value: object) -> None:
    """Check a boolean that is null when unknown (null passes before this)."""
    if not isinstance(value, bool):
        _invalid(f"{_where(event_type, field_name)} must be true, false or null")


#: One check of a payload value: the event, the field's name, the value.
_FieldCheck = Callable[[str, str, object], None]

#: Checks for fields whose shape is itself the fact, so null is refused too.
_NEVER_NULL_CHECKS: dict[str, _FieldCheck] = {"used": _check_used, "detail": _check_object}


def _checks_by_name() -> dict[str, _FieldCheck]:
    """The type table as field name to check, for fields named one by one."""
    table: dict[str, _FieldCheck] = {}
    table.update(dict.fromkeys(BOOL_OR_NONE_FIELDS, _check_bool_or_none))
    table.update(dict.fromkeys(LIST_OF_INT_FIELDS, _check_int_list))
    table.update(dict.fromkeys(LIST_OF_STR_FIELDS, _check_str_list))
    table.update(dict.fromkeys(STRING_FIELDS | STRING_OR_NONE_FIELDS, _check_text))
    table.update(
        {
            "asked_event": _check_event_ref,
            "commit": _check_commit,
            "merge_commit": _check_commit,
            "ends_by": _check_time,
            "repeat": _check_flag,
            "kept": partial(_check_counted, parts=("commits", "uncommitted_files")),
            "criteria": partial(_check_counted, parts=("met", "of")),
            "removed": _check_removed,
            "left_alone": _check_removed,
        }
    )
    return table


_CHECKS_BY_NAME = _checks_by_name()


def _check_for(field_name: str) -> _FieldCheck | None:
    """The check the type table names for one field, or None for a free field.

    Whole numbers and times are also known by their name's ending; those
    endings win over a name listed one by one, as the type table orders them.
    """
    if field_name in INT_FIELDS or field_name.endswith("_s"):
        return _check_int
    if field_name.endswith("_at"):
        return _check_time
    return _CHECKS_BY_NAME.get(field_name)


def _check_field_type(event_type: str, field_name: str, value: object) -> None:
    """Check one present payload value against the type table.

    A field dev-org could not learn is null and passes here; the shape
    of a learned value must be the type the page names. The few fields
    whose learned shape is itself the fact (``used``, ``detail``,
    ``criteria``) may not be null.
    """
    never_null = _NEVER_NULL_CHECKS.get(field_name)
    if never_null is not None:
        never_null(event_type, field_name, value)
        return
    check = _check_for(field_name)
    # A null field passes; a field with no named type is carried as built.
    if value is not None and check is not None:
        check(event_type, field_name, value)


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


def _from_one_or_none(value: object) -> bool:
    """Whether a value is null or a whole number from 1."""
    return value is None or (_is_int(value) and value >= 1)


def _names_project(value: object) -> bool:
    """Whether a value is text that is not blank."""
    return isinstance(value, str) and bool(value.strip())


#: The envelope's rules in the order they are checked: a test every
#: writable record passes, and the refusal when one does not.
_ENVELOPE_RULES: tuple[tuple[Callable[[LogRecord], bool], str], ...] = (
    (lambda r: r.schema == SCHEMA, f"record schema must be {SCHEMA!r}"),
    (lambda r: _EVENT_ID.match(r.event_id) is not None, "event_id must be 'ev-' and 12 hex digits"),
    (lambda r: _is_timestamp(r.occurred_at), "occurred_at must be a UTC time"),
    (
        lambda r: r.recorded_at is None or _is_timestamp(r.recorded_at),
        "recorded_at must be a UTC time or null",
    ),
    (lambda r: _from_one_or_none(r.seq), "seq must be a number from 1 or null"),
    (lambda r: _names_project(r.project), "project must name the project as owner/name"),
    (lambda r: _from_one_or_none(r.issue), "issue must be an issue number from 1 or null, never 0"),
    (lambda r: _from_one_or_none(r.attempt), "attempt must be a number from 1 or null"),
    (lambda r: r.source in SOURCE_VALUES, f"source must be one of {', '.join(sorted(SOURCE_VALUES))}"),
    (
        lambda r: r.causation_id is None or _EVENT_ID.match(r.causation_id) is not None,
        "causation_id must name an event by its id or be null",
    ),
)


def _validate_envelope(record: LogRecord) -> None:
    """Check one record's envelope and payload for writing (the strict path)."""
    for passes, message in _ENVELOPE_RULES:
        if not passes(record):
            _invalid(message)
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
        event_type = _read_text(data, "event_type", "")
        return cls(
            schema=_read_text(data, "schema", SCHEMA),
            seq=_read_count(data, "seq"),
            event_id=_read_event_id(data),
            event_type=event_type,
            occurred_at=_coerce_timestamp(data.get("occurred_at")) or "",
            recorded_at=_coerce_timestamp(data.get("recorded_at")),
            project=_read_text(data, "project", ""),
            issue=_read_count(data, "issue"),
            attempt=_read_count(data, "attempt"),
            source=_read_text(data, "source", "dev-org"),
            claimed=_read_lines(data, "claimed"),
            causation_id=_read_text(data, "causation_id", "") or None,
            payload=payload,
            ids=_read_ids(data),
            word=_read_text(data, "word", "") or word_for(event_type, payload),
            text=_read_text(data, "text", _fallback_text(event_type)),
            details=_read_lines(data, "details"),
            extra=_read_extra(data),
        )


def _read_text(data: Mapping[str, object], key: str, default: str) -> str:
    """One text field as read, or the default when it is missing or empty."""
    raw = data.get(key)
    return raw if isinstance(raw, str) and raw else default


def _read_count(data: Mapping[str, object], key: str) -> int | None:
    """One number from 1 as read, or None when it is missing or out of range."""
    raw = data.get(key)
    return raw if _is_int(raw) and raw >= 1 else None


def _read_lines(data: Mapping[str, object], key: str) -> tuple[str, ...]:
    """The text items of one list field; anything else is left out."""
    raw = data.get(key)
    if not isinstance(raw, Sequence) or isinstance(raw, str):
        return ()
    return tuple(item for item in raw if isinstance(item, str))


def _read_event_id(data: Mapping[str, object]) -> str:
    """The record's event id as read, or a fresh one when it is not well formed."""
    raw = data.get("event_id")
    if isinstance(raw, str) and _EVENT_ID.match(raw):
        return raw
    return f"ev-{secrets.token_hex(6)}"


def _read_ids(data: Mapping[str, object]) -> dict[str, object]:
    """The internal names as read, every name of the field table present."""
    ids: dict[str, object] = dict.fromkeys(_ID_KEYS)
    raw = data.get("ids")
    if isinstance(raw, Mapping):
        ids.update(cast("dict[str, object]", dict(raw)))
    return ids


def _fallback_text(event_type: str) -> str:
    """The text of a record that carries none: an unknown event shows its name (LOG-R3)."""
    return "" if event_type in EVENT_CATALOGUE else event_type


def _read_extra(data: Mapping[str, object]) -> dict[str, object]:
    """The fields a tolerant reader does not know, kept to be written back (LOG-R22)."""
    return {key: value for key, value in data.items() if key not in _RECORD_FIELDS}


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
