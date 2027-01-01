"""The log's record shape only grows within ``dev-org.event.v1`` (LOG-R22, issue #6723).

Records are never rewritten, so a reader of an old event needs every name it
was written with. ``event_schema_v1.json`` keeps the shape as it stood: the
record's fields, every event, and each event's required payload fields with
the type they are checked as. These tests compare the live schema with it: a
lost or retyped name fails and is named, a new name passes.
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import warnings
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.core.observe.log.log.event_shape import event_schema
from dev_org.core.observe.log.log.field_checks import payload_field_type
from dev_org.core.observe.log.log.schema import SCHEMA

if TYPE_CHECKING:
    from collections.abc import Callable

KEPT = Path(__file__).with_name("event_schema_v1.json")

#: How to record names the schema adds, said in every message of this test.
HOW_TO_ADD = (
    "To record names the schema only adds, rewrite the kept file from the live schema:\n"
    '  uv run python -c "import json; from dev_org.core.observe.log.log.event_shape import event_schema; '
    'print(json.dumps(event_schema(), indent=2, sort_keys=True))" '
    f"> {KEPT.relative_to(KEPT.parents[7])}"
)

Shape = dict[str, object]
Fields = dict[str, str]
Groups = dict[str, Fields]


def _kept() -> Shape:
    """The kept shape, as the file holds it."""
    return cast("Shape", json.loads(KEPT.read_text(encoding="utf-8")))


def _events(shape: Shape) -> dict[str, Shape]:
    """The events of one shape, by name."""
    return cast("dict[str, Shape]", shape["events"])


def _required(shape: Shape, event: str) -> Fields:
    """One event's required fields and their types, open to change in a test."""
    return cast("Fields", _events(shape)[event]["required"])


def _typed_groups(event: Shape) -> Groups:
    """One event's typed field groups: the required ones, then one per outcome."""
    conditional = cast("Groups", event.get("conditional", {}))
    groups: Groups = {"required": cast("Fields", event.get("required", {}))}
    groups.update({f"required when {outcome}": fields for outcome, fields in conditional.items()})
    return groups


def _lost_fields(where: str, kept: Fields, now: Fields) -> list[str]:
    """The fields of one group that were dropped, renamed or retyped."""
    lost: list[str] = []
    for name, kind in kept.items():
        if name not in now:
            lost.append(f"{where}: field {name!r} ({kind}) is gone")
        elif now[name] != kind:
            lost.append(f"{where}: field {name!r} was {kind}, now {now[name]}")
    return lost


def _lost_in_event(name: str, kept: Shape, now: Shape) -> list[str]:
    """What one kept event lost in the live schema."""
    now_groups = _typed_groups(now)
    lost: list[str] = []
    for group, fields in _typed_groups(kept).items():
        lost += _lost_fields(f"{name} {group}", fields, now_groups.get(group, {}))
    return lost


def lost(kept: Shape, now: Shape) -> list[str]:
    """Every name or type the kept shape has and the live one lacks."""
    now_fields = cast("list[str]", now["record_fields"])
    gone = [
        f"record field {field!r} is gone"
        for field in cast("list[str]", kept["record_fields"])
        if field not in now_fields
    ]
    now_events = _events(now)
    for name, event in _events(kept).items():
        if name not in now_events:
            gone.append(f"event {name!r} is gone")
            continue
        gone += _lost_in_event(name, event, now_events[name])
    return gone


def _added_fields(name: str, kept: Shape, now: Shape) -> list[str]:
    """The fields one event kept in the file gained in the live schema."""
    kept_groups = _typed_groups(kept)
    new: list[str] = []
    for group, fields in _typed_groups(now).items():
        new += [
            f"{name} {group}: field {field!r}" for field in fields if field not in kept_groups.get(group, {})
        ]
    return new


def added(kept: Shape, now: Shape) -> list[str]:
    """The events and required fields the live shape has and the kept one lacks."""
    kept_events = _events(kept)
    new: list[str] = []
    for name, event in _events(now).items():
        if name not in kept_events:
            new.append(f"event {name!r}")
            continue
        new += _added_fields(name, kept_events[name], event)
    return new


def check_growth(kept: Shape, now: Shape) -> None:
    """Fail on anything lost, naming it; warn on anything added, saying how to record it."""
    gone = lost(kept, now)
    if gone:
        pytest.fail(
            "The log's record shape lost names within dev-org.event.v1 (LOG-R22); "
            "a removal or a new meaning needs a new schema version:\n  "
            + "\n  ".join(gone)
            + f"\n{HOW_TO_ADD}"
        )
    new = added(kept, now)
    if new:
        warnings.warn("The schema adds:\n  " + "\n  ".join(new) + f"\n{HOW_TO_ADD}", stacklevel=2)


def test_kept_file_is_read_from_the_log_schema() -> None:
    """The kept file names the v1 shape, and each field's type is the one the schema checks."""
    kept = _kept()
    assert kept["schema"] == SCHEMA
    assert "delivery.picked" in _events(kept)
    for event in _events(kept).values():
        for fields in _typed_groups(event).values():
            assert {name: payload_field_type(name) for name in fields} == fields


def test_the_live_schema_only_grows() -> None:
    """The live schema keeps every name and type the kept file holds."""
    check_growth(_kept(), event_schema())


def _drop_event(shape: Shape) -> str:
    del _events(shape)["delivery.picked"]
    return "event 'delivery.picked' is gone"


def _rename_field(shape: Shape) -> str:
    required = _required(shape, "loop.started")
    required["start_by"] = required.pop("started_by")
    return "loop.started required: field 'started_by' (text) is gone"


def _retype_field(shape: Shape) -> str:
    _required(shape, "loop.started")["version"] = "int"
    return "loop.started required: field 'version' was text, now int"


@pytest.mark.parametrize("change", [_drop_event, _rename_field, _retype_field])
def test_a_lost_name_fails_and_is_named(change: Callable[[Shape], str]) -> None:
    """Dropping an event, renaming a required field or changing its type fails, naming the loss."""
    now = copy.deepcopy(_kept())
    expected = change(now)
    with pytest.raises(pytest.fail.Exception) as failure:
        check_growth(_kept(), now)
    assert expected in str(failure.value)
    assert HOW_TO_ADD in str(failure.value)


def test_only_adding_passes_and_says_how_to_record_it() -> None:
    """A new event and a new required field pass; the warning says how to add them to the kept file."""
    now = copy.deepcopy(_kept())
    _events(now)["task.renamed"] = {"required": {"title": "text"}, "conditional": {}}
    _required(now, "loop.started")["host"] = "text"
    with pytest.warns(UserWarning, match="The schema adds") as said:
        check_growth(_kept(), now)
    message = str(said[0].message)
    assert "event 'task.renamed'" in message
    assert "loop.started required: field 'host'" in message
    assert HOW_TO_ADD in message


def test_the_command_it_gives_writes_the_live_shape_to_the_kept_file() -> None:
    """The command the messages give prints the live shape and points at the kept file."""
    command = HOW_TO_ADD.splitlines()[1]
    code = command.split('"')[1]
    target = command.rsplit("> ", 1)[1]
    printed = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60
    ).stdout
    assert json.loads(printed) == event_schema()
    assert KEPT.parents[7] / target == KEPT
