"""A proposed split is the same after being written to a comment and read back.

The owner approves a split from the data stored in an issue comment
(BOARD-E16), so a field lost between writing and reading would be lost
without a word. These tests pin the exact written data, the way back, and
what malformed data does.
"""

from __future__ import annotations

import ast
import json
import pathlib
from dataclasses import MISSING, fields

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.plan.slices.split import proposal as proposal_module
from dev_org.core.plan.slices.split.proposal import (
    SplitError,
    SplitPart,
    SplitProposal,
    proposal_from_dict,
    proposal_to_dict,
)

FULL = SplitProposal(
    kind="split",
    parts=(
        SplitPart(
            part=2,
            criteria=(3, 4),
            issue=7,
            title="Total the export",
            depends_on=(5,),
            depends_on_parts=(1,),
            expected_files=("shop/export.py", "tests/test_export.py"),
            keeps_pr=9,
            short_name="export-total",
            why="The totals build on the export.",
            rules=("SHOP-R1", "SHOP-R2"),
        ),
    ),
    surface="orders-page",
    target_rules=("SHOP-R1", "SHOP-R2"),
    attempt=3,
    pr=11,
    asked_at="2026-12-21T20:12:30Z",
)

#: The full proposal as written, in the order the comment shows it.
FULL_TEXT = """{
  "kind": "split",
  "parts": [
    {
      "part": 2,
      "issue": 7,
      "criteria": [3, 4],
      "depends_on": [5],
      "title": "Total the export",
      "depends_on_parts": [1],
      "expected_files": ["shop/export.py", "tests/test_export.py"],
      "keeps_pr": 9,
      "short_name": "export-total",
      "why": "The totals build on the export.",
      "rules": ["SHOP-R1", "SHOP-R2"]
    }
  ],
  "surface": "orders-page",
  "target_rules": ["SHOP-R1", "SHOP-R2"],
  "attempt": 3,
  "pr": 11,
  "asked_at": "2026-12-21T20:12:30Z"
}"""

MINIMAL = SplitProposal(kind="finish", parts=(SplitPart(part=1, criteria=(1, 2)),))
MINIMAL_TEXT = """{
  "kind": "finish",
  "parts": [{"part": 1, "issue": null, "criteria": [1, 2], "depends_on": []}]
}"""

#: Set, but false in a condition: these are written, not left out.
ZEROED = SplitProposal(
    kind="split",
    parts=(SplitPart(part=1, criteria=(), title="", keeps_pr=0, short_name="", why=""),),
    surface="",
    attempt=0,
    pr=0,
    asked_at="",
)
ZEROED_TEXT = """{
  "kind": "split",
  "parts": [
    {
      "part": 1, "issue": null, "criteria": [], "depends_on": [],
      "title": "", "keeps_pr": 0, "short_name": "", "why": ""
    }
  ],
  "surface": "", "attempt": 0, "pr": 0, "asked_at": ""
}"""


def _left_at_default(filled: SplitPart | SplitProposal) -> list[str]:
    """The optional fields the example does not set."""
    optional = [field for field in fields(filled) if field.default is not MISSING]
    return [field.name for field in optional if getattr(filled, field.name) == field.default]


def test_the_full_example_sets_every_field() -> None:
    """A field added later must join the example, and so the round trip."""
    assert _left_at_default(FULL) == []
    assert _left_at_default(FULL.parts[0]) == []


@pytest.mark.parametrize(
    ("proposal", "text"),
    [(FULL, FULL_TEXT), (MINIMAL, MINIMAL_TEXT), (ZEROED, ZEROED_TEXT)],
    ids=["every-field", "required-only", "set-but-empty"],
)
def test_a_proposal_is_the_same_after_being_written_and_read(proposal: SplitProposal, text: str) -> None:
    """The written data is exact, key order included, and reads back equal."""
    written = json.dumps(proposal_to_dict(proposal))
    assert written == json.dumps(json.loads(text))
    assert proposal_from_dict(json.loads(written)) == proposal


@pytest.mark.parametrize(
    ("part", "reason"),
    [
        ({"criteria": [1, 2]}, "'part'"),
        ({"part": None}, "int() argument must be"),
        ({"part": "first"}, "invalid literal for int()"),
    ],
    ids=["no-number", "null-number", "word-for-number"],
)
def test_a_part_without_a_usable_number_is_refused(part: dict[str, object], reason: str) -> None:
    """The refusal says the proposal is malformed, and why."""
    with pytest.raises(SplitError) as refusal:
        proposal_from_dict({"kind": "split", "parts": [part]})
    assert str(refusal.value).startswith(f"the split proposal is malformed: {reason}")


def test_values_of_the_wrong_kind_read_as_absent() -> None:
    """Only a part's number is required; other wrong values fall away."""
    words = ("title", "short_name", "why", "surface", "asked_at")
    others = ("criteria", "issue", "depends_on", "depends_on_parts", "expected_files", "keeps_pr", "rules")
    wrong: dict[str, object] = {**dict.fromkeys(words, 5), **dict.fromkeys(others, "x")}
    wrong |= {"target_rules": "x", "attempt": "x", "pr": "x"}
    data = {**wrong, "parts": ["not a part", {**wrong, "part": "1"}]}
    assert proposal_from_dict(data) == SplitProposal(kind="", parts=(SplitPart(part=1, criteria=()),))
    assert proposal_from_dict({"kind": "split", "parts": "x"}) == SplitProposal(kind="split")
    mixed = {"part": 1, "criteria": [1, "x", 2], "rules": ["SHOP-R1", 5]}
    read = SplitPart(part=1, criteria=(1, 2), rules=("SHOP-R1",))
    assert proposal_from_dict({"kind": "split", "parts": [mixed]}).parts == (read,)


def test_reading_and_writing_stay_in_small_steps() -> None:
    """One part is read and written on its own, nothing is tangled, and the writer switches off no limit."""
    source = pathlib.Path(proposal_module.__file__).read_text(encoding="utf-8")
    functions = {node.name: node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)}
    steps = {"_part_from_dict", "_part_to_dict", "_read_optional", "_write_optional"}

    assert steps <= functions.keys()
    assert {name: complexity(node) for name, node in functions.items() if complexity(node) > 10} == {}
    assert "noqa" not in (ast.get_source_segment(source, functions["proposal_to_dict"]) or "noqa")
