"""The scorecard of a generation's record is laid out in its own file (issue #3110)."""

from __future__ import annotations

import ast
import pathlib

from dev_org.foundation.state.generation_record import scorecard
from dev_org.foundation.state.generation_record import scorecard as record_scorecard
from dev_org.foundation.state.generation_record import text as record

#: A record's twin with one kept, one worse and one lost row, one in each deciding tier.
MIXED: dict[str, object] = {
    "schema": record.SCHEMA,
    "generation": 3,
    "verdict": "refused",
    "written_by_generation": 2,
    "scorecard": [
        {
            "tier": "must_not_lose",
            "measure": "held_out_examples",
            "parent": [12, 12],
            "candidate": [9, 12],
            "verdict": "lost",
        },
        {
            "tier": "must_not_get_worse",
            "measure": "task_set_as_expected",
            "parent": [18, 20],
            "candidate": [15, 20],
            "tolerance": 1,
            "verdict": "worse",
        },
        {
            "tier": "builder_test",
            "measure": "builder_set_as_expected",
            "parent": [5, 5],
            "candidate": [4, 5],
            "tolerance": 1,
            "floor": 3,
            "verdict": "kept",
        },
    ],
}

#: The table those rows print, to the column.
MIXED_TABLE = """\
                                   generation 2   candidate 3  verdict
MUST NOT LOSE
  held-out examples                 12 of 12        9 of 12     LOST 3
MUST NOT GET WORSE                 tolerance: 1 of 20 deliveries
  task set: ended as expected       18 of 20       15 of 20     WORSE, 3 fewer
BUILDER TEST                       tolerance: 1 of 5, at least 3 of 5
  builder set: ended as expected     5 of 5         4 of 5      kept, 1 fewer
"""


def _imported(source: str) -> set[str]:
    """Every module a source file names in an import, with the names taken from it."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            names.add(module)
            names.update(f"{module.rstrip('.')}.{alias.name}" for alias in node.names)
    return names


def _imports_the_record(source: str) -> bool:
    """Whether a file of the state folder imports ``record.py``, by its full or relative name."""
    return bool(_imported(source) & {"dev_org.foundation.state.record", ".record"})


def test_the_scorecard_never_imports_the_record() -> None:
    for name in ("scorecard_lines", "row_verdict_text"):
        assert getattr(record, name) is getattr(record_scorecard, name)
        assert getattr(record, name) is getattr(scorecard, name)
        assert getattr(record, name).__module__ == "dev_org.foundation.state.generation_record.scorecard"
    for module in (record_scorecard, scorecard):
        source = pathlib.Path(module.__file__).read_text(encoding="utf-8")
        assert not _imports_the_record(source)
        assert not (_imported(source) & {"dev_org.foundation.state.generation_record.text", ".text"})


def test_each_way_to_import_the_record_is_seen() -> None:
    ways = (
        "import dev_org.foundation.state.record",
        "from dev_org.foundation.state import record",
        "from dev_org.foundation.state.record import render",
        "from . import record",
        "from .record import render",
    )
    assert [way for way in ways if not _imports_the_record(way)] == []
    assert not _imports_the_record("from dev_org.foundation.state.record_check import as_dict")


def test_a_kept_a_worse_and_a_lost_row_print_as_before() -> None:
    assert f"\n\n{MIXED_TABLE}\nNEEDS YOU 0\n" in record.render(MIXED)
