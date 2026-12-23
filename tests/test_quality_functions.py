"""The measurement keeps its worst functions for the Complexity view (issue #3303)."""

from __future__ import annotations

from dev_org.agents.protocol import FileFacts, FunctionFacts
from dev_org.core.quality import functions


def _func(name: str, cc: int | None, body: int | None, args: int) -> FunctionFacts:
    return FunctionFacts(name, (body or 5) + 1, body, cc, args, 0)


def test_the_measurement_keeps_the_most_complex_longest_and_widest_functions() -> None:
    facts = FileFacts(
        "src/a.py", 100, (_func("deep", 30, 10, 1), _func("long", 2, 90, 1), _func("wide", 1, None, 7),
                          _func("unread", None, 99, 9)), (), ())  # fmt: skip
    kept = functions.worst({"a": [facts]}, kept=2)
    assert [f["name"] for f in kept["worst_functions"]] == ["deep", "long"]
    assert [f["name"] for f in kept["longest_functions"]] == ["long", "deep"]
    assert [f["name"] for f in kept["most_args"]] == ["wide", "deep"]
    assert kept["most_args"][0] == {
        "name": "wide", "file": "src/a.py", "module": "a",
        "cc": 1, "body": 6, "length": 6, "args": 7, "flags": 0,
    }  # fmt: skip
