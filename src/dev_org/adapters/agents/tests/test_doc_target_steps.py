"""The files and texts a criterion names, held while the reading is split (issue #2874)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.delivery.checks import doc_criteria
from dev_org.core.delivery.checks.doc_criteria import DocTarget, doc_target

_CASES: dict[str, tuple[str, DocTarget | None]] = {
    "a quoted file and a quoted phrase": (
        "`docs/guide.md` gains the section `First steps`.",
        DocTarget(files=("docs/guide.md",), texts=("First steps",)),
    ),
    "every kind of quotation mark": (
        '"docs/guide.rst" gains “First steps” and `Next steps`.',
        DocTarget(files=("docs/guide.rst",), texts=("First steps", "Next steps")),
    ),
    "a bare file name": (
        "The page docs/guide.txt gains `First steps`.",
        DocTarget(files=("docs/guide.txt",), texts=("First steps",)),
    ),
    "a quoted file comes before a bare one": (
        "Both first.md and `second.adoc` gain `First steps`.",
        DocTarget(files=("second.adoc", "first.md"), texts=("First steps",)),
    ),
    "a quoted file in capitals": (
        "`README.MD` gains `First steps`.",
        DocTarget(files=("README.MD",), texts=("First steps",)),
    ),
    "a phrase that ends in a file name": (
        "The guide says `see notes.md`.",
        DocTarget(files=("notes.md",), texts=("see notes.md",)),
    ),
    "a rule's name": (
        "`docs/guide.md` states GIT-R14 and BOARD-4b.",
        DocTarget(files=("docs/guide.md",), texts=("GIT-R14", "BOARD-4b")),
    ),
    "a quoted phrase comes before a rule's name": (
        "`docs/guide.md` states GIT-R14 under `First steps`.",
        DocTarget(files=("docs/guide.md",), texts=("First steps", "GIT-R14")),
    ),
    "repeated names": (
        "`a.md`, `a.md`, a.md, b.md and b.md gain `One`, `One`, `GIT-R1`, GIT-R1, GIT-R2 and GIT-R2.",
        DocTarget(files=("a.md", "b.md"), texts=("One", "GIT-R1", "GIT-R2")),
    ),
    "blank quotes and spaces inside quotes": (
        "` docs/guide.md ` gains ` ` and ` First steps `.",
        DocTarget(files=("docs/guide.md",), texts=("First steps",)),
    ),
    "no file": ("The page gains `First steps` and GIT-R14.", None),
    "no text": ("`docs/guide.md` is easier to read than other.md.", None),
    "neither": ("The cart total includes shipping.", None),
    "nothing at all": ("", None),
}


@pytest.mark.parametrize("name", _CASES)
def test_a_criterion_names_the_same_files_and_texts(name: str) -> None:
    text, expected = _CASES[name]

    assert doc_target(text) == expected


def test_every_function_of_the_document_criteria_stays_within_complexity_ten() -> None:
    """Each function is measured the way the quality report measures it."""
    tree = ast.parse(Path(doc_criteria.__file__).read_text(encoding="utf-8"))
    measured = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}

    assert "doc_target" in measured
    assert {name: value for name, value in measured.items() if value > 10} == {}
