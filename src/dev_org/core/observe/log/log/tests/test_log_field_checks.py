"""Every field kind of the log's type table accepts and refuses as it always has.

The payload checks moved from one long branch chain to a table from field
kind to check (issue #2435). These cases pin, for each kind the schema
knows, one value it accepts and one it refuses, with the refusal's exact
words, so the table says what the chain said.
"""

from __future__ import annotations

import pytest

from dev_org.core.observe.log.log import schema
from dev_org.core.observe.log.log.schema import InvalidRecordError, make_record

_EVENT = "some.event"

#: The one check every payload value meets, taken as the writer's path takes it.
check_field_type = vars(schema)["_check_field_type"]

#: One case per field kind: the field, a value it accepts, one it refuses,
#: and the words of that refusal after the field's name.
_KIND_CASES: list[tuple[str, object, object, str]] = [
    ("pr", 21, "21", "must be whole seconds or an integer"),
    ("interval_s", 60, True, "must be whole seconds or an integer"),
    ("started_at", "2026-12-21T10:00:00Z", "tomorrow", "must be a UTC time"),
    ("ends_by", "2026-12-21T10:00:00Z", "2026-13-01T00:00:00Z", "must be a UTC time"),
    ("merge_commit", "a" * 40, "abc", "must be 40 hex digits"),
    ("title", "Cart total", 7, "must be text"),
    ("provider", "deepseek", ["deepseek"], "must be text"),
    ("asked_event", "ev-0123456789ab", "ev-1", "must name an event by its id"),
    ("files", ["a.py"], ["a.py", 1], "must be a list of strings"),
    ("waiting", [12, 13], [12, True], "must be a list of issue numbers"),
    ("repeat", False, "no", "must be true or false"),
    ("draft", True, 1, "must be true, false or null"),
    ("detail", {}, None, "must be an object"),
    ("used", {"engine_s": None, "tokens": 9, "money": None}, None, "must be the engine's report"),
    (
        "kept",
        {"commits": 1, "uncommitted_files": 0},
        {"commits": 1},
        "part 'uncommitted_files' must be an integer",
    ),
    ("criteria", {"met": 2, "of": 4}, {"met": 2, "of": 4, "x": 1}, "has unknown part(s): x"),
    (
        "removed",
        [{"kind": "worktree", "name": "w"}],
        [{"kind": "garden", "name": "w"}],
        "entries must name a kind and a name",
    ),
]


@pytest.mark.parametrize(("field_name", "good", "bad", "words"), _KIND_CASES)
def test_each_field_kind_accepts_its_shape_and_refuses_with_the_same_words(
    field_name: str, good: object, bad: object, words: str
) -> None:
    """A good value passes; a wrong one is refused naming the event and the field."""
    check_field_type(_EVENT, field_name, good)
    with pytest.raises(InvalidRecordError) as refused:
        check_field_type(_EVENT, field_name, bad)
    assert str(refused.value) == f"{_EVENT} payload field {field_name!r} {words}"


@pytest.mark.parametrize("field_name", ["pr", "started_at", "title", "files", "draft", "kept", "removed"])
def test_a_field_that_could_not_be_learned_is_null_and_passes(field_name: str) -> None:
    """Null stands for a value dev-org could not learn, for every kind but the facts."""
    check_field_type(_EVENT, field_name, None)


def test_a_field_with_no_named_kind_is_carried_as_built() -> None:
    """A field the type table does not name is not checked at all."""
    check_field_type(_EVENT, "free_form", object())


def test_a_writer_meets_the_same_refusal_through_the_record_it_builds() -> None:
    """The table is the check a writer runs into when it builds a record."""
    payload = {
        "pr": 21,
        "merge_commit": "abc",
        "by": "dev-org",
        "rule": "green_complete_unprotected",
        "approved_by": None,
    }
    with pytest.raises(InvalidRecordError) as refused:
        make_record("pr.merged", "example/shop", payload, issue=11)
    assert str(refused.value) == "pr.merged payload field 'merge_commit' must be 40 hex digits"
