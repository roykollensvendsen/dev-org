"""The measurement keeps its worst functions for the Complexity view (issue #3303)."""

from __future__ import annotations

from pathlib import Path

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import functions
from dev_org.entries.tui.quality import complexity
from dev_org.model.contracts.adapter_contracts.language import FileFacts, FunctionFacts

SRC = Path(__file__).parents[1] / "src" / "dev_org"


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


def test_the_complexity_view_draws_the_functions_measured_in_this_repository() -> None:
    adapter = PythonAdapter()
    read = {
        "core.observe.quality.quality": [
            adapter.read(SRC, p) for p in adapter.files(SRC / "core" / "observe" / "quality" / "quality")
        ]
    }
    doc = functions.worst(read)
    drawn = complexity.rows(doc)
    # Each function once, told apart by its place, since two files may share a function's name.
    shown = [(cells[5].plain, cells[4].plain) for _, cells in drawn]
    listed = {(complexity.place(f), f["name"]) for name, _ in functions.LISTS for f in doc[name]}
    assert drawn
    assert sorted(shown) == sorted(listed)
    ccs = [int(cells[0].plain) for _, cells in drawn]
    assert ccs == sorted(ccs, reverse=True)
    assert all(cells[5].plain.endswith(".py") for _, cells in drawn)
