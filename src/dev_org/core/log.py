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
to dev-org's own log files. The loop's own events (slice 2) and the
printed page (slice 3) build on this contract.
"""

from __future__ import annotations

import dataclasses
import fcntl
import json
import os
import re
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn, TypeGuard, cast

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
_STRING_OR_NONE_FIELDS = frozenset({"resumes", "next", "read_first", "was", "now"})

#: Payload fields that hold a list of strings.
_LIST_OF_STR_FIELDS = frozenset({"files", "failed", "labels", "change"})

#: Payload fields that hold a list of issue numbers.
_LIST_OF_INT_FIELDS = frozenset({"waiting", "held_by", "running", "runs_on"})

#: Payload fields that hold a boolean, or null when unknown.
_BOOL_OR_NONE_FIELDS = frozenset({"draft", "engine_alive"})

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


def operator_place(env: Mapping[str, str] | None = None) -> Path:
    """The operator's log folder: the default when no setting names a place."""
    del env  # the operator's place is fixed by the home folder, not the setting
    return Path.home() / ".local" / "state" / "dev-org" / "log"


class FileLogStore:
    """The log store on disk: one file, numbered as events arrive (LOG-R4).

    The store file holds one record per line. ``append`` validates the
    record against the catalogue, numbers it with the next ``seq`` and
    stamps ``recorded_at``; reads come back oldest first. When the store
    file cannot be written, the event is kept in ``kept.jsonl`` in the
    same shape instead (LOG-R2).
    """

    def __init__(
        self,
        place: str | Path | None = None,
        *,
        under_test: bool | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        """Bind the store to ``place``, the one setting, or the operator default."""
        env_map = os.environ if env is None else env
        configured = str(place) if place is not None else env_map.get(LOG_DIR_ENV)
        self.place = Path(configured).expanduser() if configured else operator_place()
        self._under_test = ("PYTEST_CURRENT_TEST" in env_map) if under_test is None else under_test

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
        """Every stored record, oldest first and newest last, in ``seq`` order."""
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

    def _write_to_store(self, record: LogRecord) -> LogRecord:
        """Append one record to the store file, numbered as it arrives."""
        self.place.mkdir(parents=True, exist_ok=True)
        with self.store_path.open("a+", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            handle.seek(0)
            seq = 1
            for line in handle:
                if line.strip():
                    seq = max(seq, self._seq_of_line(line) + 1)
            stored = dataclasses.replace(record, seq=seq, recorded_at=_format_ts(datetime.now(UTC)))
            handle.seek(0, os.SEEK_END)
            handle.write(f"{stored.to_json_line()}\n")
            handle.flush()
            return stored

    def _append_line(self, path: Path, record: LogRecord) -> None:
        """Append one record to a kept-events file."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            handle.write(f"{record.to_json_line()}\n")

    def _read_records(self, path: Path) -> list[LogRecord]:
        """Every record in one log file; an unreadable line is an error, not a gap."""
        if not path.exists():
            return []
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            _log_fail("the log store cannot be read")
        records: list[LogRecord] = []
        for line in lines:
            if not line.strip():
                continue
            try:
                data = json.loads(line)
            except ValueError:
                _log_fail("the log store holds a line that cannot be read")
            if not isinstance(data, dict):
                _log_fail("the log store holds a line that cannot be read")
            records.append(LogRecord.from_dict(cast("dict[str, object]", data)))
        return records

    @staticmethod
    def _seq_of_line(line: str) -> int:
        """The ``seq`` one stored line carries, 0 when it carries none yet."""
        try:
            data = json.loads(line)
        except ValueError:
            _log_fail("the log store holds a line that cannot be read")
        if not isinstance(data, dict):
            _log_fail("the log store holds a line that cannot be read")
        seq = data.get("seq")
        return seq if _is_int(seq) and seq >= 1 else 0


__all__ = [
    "EVENT_TYPES",
    "KEPT_FILENAME",
    "LOG_DIR_ENV",
    "OPERATOR_LOG_MESSAGE",
    "SCHEMA",
    "SOURCE_VALUES",
    "STORE_FILENAME",
    "FileLogStore",
    "InvalidRecordError",
    "LogError",
    "LogRecord",
    "OperatorLogWriteRefusedError",
    "UnknownEventError",
    "make_record",
    "operator_place",
    "validate_record",
    "word_for",
]
