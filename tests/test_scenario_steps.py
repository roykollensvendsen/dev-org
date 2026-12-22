"""Reading a test scenario and resetting it happens in small steps, and says the same (issue #2732)."""

from __future__ import annotations

import pytest

from dev_org.core import scenario as core

_FIRST: dict[str, object] = {"key": "first", "title": "First", "body": "Do it.", "outcome": "merged"}
_GOOD: dict[str, object] = {"key": "second", "title": "Second", "body": "Do it.", "outcome": "merged"}

_NOT_A_TABLE = "each [[case]] must be a table"
_NO_KEY = "case ?: key is missing"
_NO_TITLE = "case second: title is missing"
_NO_BODY = "case second: body is missing"
_NO_OUTCOME = "case second: outcome is missing"
_TWICE = "case first: the key is used twice"
_ODD_OUTCOME = "case second: outcome 'lost' is not one of merged, merged-after-retry, refused, split"
_NO_REASON = "case second: a refused case must name its reason"
_LATER = "case second: the body names third, which is not an earlier case"
_LABELS = "case second: labels must be a list of names"


@pytest.mark.parametrize(
    ("raw", "words"),
    [
        # One fault at a time.
        ("second", _NOT_A_TABLE),
        ({**_GOOD, "key": ""}, _NO_KEY),
        ({**_GOOD, "key": 7}, "case 7: key is missing"),
        ({**_GOOD, "title": ""}, _NO_TITLE),
        ({**_GOOD, "title": 7}, _NO_TITLE),
        ({**_GOOD, "body": ""}, _NO_BODY),
        ({**_GOOD, "outcome": ""}, _NO_OUTCOME),
        ({**_GOOD, "key": "first"}, _TWICE),
        ({**_GOOD, "outcome": "lost"}, _ODD_OUTCOME),
        ({**_GOOD, "outcome": "refused"}, _NO_REASON),
        ({**_GOOD, "body": "After {issue:third}."}, _LATER),
        ({**_GOOD, "body": "After {issue:first} and {issue:third}."}, _LATER),
        (
            {**_GOOD, "body": "After {issue:second}."},
            "case second: the body names second, which is not an earlier case",
        ),
        ({**_GOOD, "labels": "ready"}, _LABELS),
        ({**_GOOD, "labels": ["ready", 7]}, _LABELS),
        # Two faults: the earlier check wins, for each neighbouring pair.
        ({}, _NO_KEY),
        ({**_GOOD, "title": "", "body": ""}, _NO_TITLE),
        ({**_GOOD, "body": "", "outcome": ""}, _NO_BODY),
        ({**_GOOD, "key": "first", "outcome": ""}, "case first: outcome is missing"),
        ({**_GOOD, "key": "first", "outcome": "lost"}, _TWICE),
        ({**_GOOD, "outcome": "lost", "body": "After {issue:third}."}, _ODD_OUTCOME),
        ({**_GOOD, "outcome": "refused", "body": "After {issue:third}."}, _NO_REASON),
        ({**_GOOD, "body": "After {issue:third} and {issue:fourth}."}, _LATER),
        ({**_GOOD, "body": "After {issue:third}.", "labels": "ready"}, _LATER),
    ],
)
def test_each_scenario_refusal_keeps_its_words(raw: object, words: str) -> None:
    with pytest.raises(core.ScenarioError) as refused:
        core.parse_scenario({"case": [_FIRST, raw]})
    assert str(refused.value) == words


def test_a_sound_case_keeps_every_field() -> None:
    raw = {
        **_GOOD,
        "body": "After {issue:first}.",
        "outcome": "refused",
        "reason": "too long",
        "labels": ["ready"],
    }
    read = core.parse_scenario({"case": [_FIRST, raw]})
    assert read.cases == (
        core.ScenarioCase("first", "First", "Do it.", (), "merged"),
        core.ScenarioCase("second", "Second", "After {issue:first}.", ("ready",), "refused", "too long"),
    )
