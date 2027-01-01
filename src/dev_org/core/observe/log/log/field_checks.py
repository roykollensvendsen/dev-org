"""The checks of single payload fields: one value in, or one refusal out (LOG-R3).

Each check takes an event's name, a field's name and a value, and raises
:class:`InvalidRecordError` when the value is not of the type the log page's
type table names. :func:`_check_field_type` picks the check by the field's
name. The record schema (:mod:`dev_org.core.observe.log.log.schema`) builds on this
module and is never imported here, so the refusals a check raises and the
small tests of a value that both need live here too.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from functools import partial
from typing import NoReturn, TypeGuard, cast

from dev_org.core.observe.log.log.payload_fields import (
    BOOL_OR_NONE_FIELDS,
    INT_FIELDS,
    LIST_OF_INT_FIELDS,
    LIST_OF_STR_FIELDS,
    STRING_FIELDS,
    STRING_OR_NONE_FIELDS,
)

_EVENT_ID = re.compile(r"^ev-[0-9a-f]{12}$")
_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_HEX40 = re.compile(r"^[0-9a-fA-F]{40}$")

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


class LogReadRefusedError(LogError):
    """The system refused this user a read of the log store (CLI-R8).

    It is told apart from an unreadable store: the store may be whole, but
    the caller may not read it, so the command answers with exit 4, not 3.
    """


class InvalidRecordError(LogError):
    """A record does not carry the fields, names or payloads the page requires."""


def _invalid(message: str) -> NoReturn:
    """Refuse one record; the message names fields, never addresses."""
    raise InvalidRecordError(message) from None


def _is_int(value: object) -> TypeGuard[int]:
    """Whether a value is a whole number (a boolean is not one)."""
    return isinstance(value, int) and not isinstance(value, bool)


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
    """Check a ``removed`` or ``left_alone`` list of what was taken away.

    An entry names a kind and a name; a ``left_alone`` entry may also say
    why it was kept, as a ``reason`` (issue #5853).
    """
    if not isinstance(value, Sequence) or isinstance(value, str):
        _invalid(f"{event_type} payload field {field_name!r} must be a list")
    allowed = {"kind", "name", "reason"} if field_name == "left_alone" else {"kind", "name"}
    for entry in value:
        if not _removed_entry_ok(entry, allowed):
            _invalid(f"{event_type} payload field {field_name!r} entries must name a kind and a name")


def _removed_entry_ok(entry: object, allowed: set[str]) -> bool:
    """Whether one entry names a known kind and a name, with only allowed text parts."""
    if not isinstance(entry, Mapping) or not {"kind", "name"} <= set(entry) <= allowed:
        return False
    if entry.get("kind") not in _REMOVED_KINDS:
        return False
    return all(isinstance(entry[part], str) for part in entry)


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


def _check_named_text(event_type: str, field_name: str, value: object) -> None:
    """Check text that names something, so an empty string is refused (BOX-R6)."""
    if not isinstance(value, str) or not value.strip():
        _invalid(f"{_where(event_type, field_name)} must be a name or null, never empty")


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
            "engine_session": _check_named_text,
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


def payload_field_type(field_name: str) -> str:
    """The type one payload field is checked as, named by its check ("any" when unchecked)."""
    check = _NEVER_NULL_CHECKS.get(field_name) or _check_for(field_name)
    if check is None:
        return "any"
    parts = getattr(check, "keywords", {}).get("parts", ())
    name = getattr(check, "func", check).__name__.removeprefix("_check_")
    return f"{name}({','.join(parts)})" if parts else name
