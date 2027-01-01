"""The exact evidence line under a criterion, kind by kind (issue #2689).

A wrong line refuses good work, so every kind is pinned word for word before
the function that chooses between them is split into small steps.
"""

from __future__ import annotations

import ast
import pathlib
from dataclasses import dataclass, field

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.model.board import lifecycle
from dev_org.model.board.lifecycle import CriterionEvidence, criterion_evidence

TEXT = "The cart total includes shipping."
TEST = "tests/test_cart.py::test_total"
DOCUMENT = 'docs/guide.md "Run the checks first"'

#: What the caller read for a criterion whose changed test passed; a case changes only what it is about.
PASSED: dict[str, object] = {
    "report_present": True,
    "named_test": TEST,
    "junit_present": True,
    "test_result": "passed",
    "test_changed": True,
    "local_checks_passed": True,
}


def _guide(path: str) -> str | None:
    """The branch head holds one document, with the phrase wrapped over two lines."""
    return "Run the checks\nfirst, then push." if path == "docs/guide.md" else None


@dataclass(frozen=True)
class Case:
    """One kind of evidence: what differs from a passed test, and the line it gives."""

    name: str
    line: str
    given: dict[str, object] = field(default_factory=dict)


CASES = (
    Case(
        "no report",
        "Unknown: the engine left no report.",
        {"report_present": False},
    ),
    Case("no evidence named", "Not met: no evidence was named.", {"named_test": None}),
    Case("empty evidence named", "Not met: no evidence was named.", {"named_test": ""}),
    Case(
        "document holds the phrase, with no test results",
        'Checked: "Run the checks first" is in docs/guide.md.',
        {"named_test": DOCUMENT, "read_file": _guide, "junit_present": False, "test_result": None},
    ),
    Case(
        "document holds the phrase but the checks failed",
        'Claimed: "Run the checks first" is in docs/guide.md; the checks did not pass.',
        {"named_test": DOCUMENT, "read_file": _guide, "local_checks_passed": False},
    ),
    Case(
        "document lacks the phrase",
        'Not met: "Skip the checks" is not in docs/guide.md.',
        {"named_test": 'docs/guide.md "Skip the checks"', "read_file": _guide},
    ),
    Case(
        "document is missing",
        'Not met: "Run the checks first" is not in docs/gone.md.',
        {"named_test": 'docs/gone.md "Run the checks first"', "read_file": _guide},
    ),
    Case(
        "document named but no way to read it",
        f"Not met: `{DOCUMENT}` was not found.",
        {"named_test": DOCUMENT, "test_result": None, "test_changed": False},
    ),
    Case(
        "a test, although files can be read",
        "Checked: `test_total` passed.",
        {"read_file": _guide},
    ),
    Case(
        "no test results",
        "Unknown: the checks name no tests.",
        {"junit_present": False, "test_result": None},
    ),
    Case(
        "not found",
        "Not met: `test_total` was not found.",
        {"test_result": None, "test_changed": False},
    ),
    Case(
        "changed here but not reported",
        "Skipped here: `test_total` was skipped: the local run did not report it; CI decides.",
        {"test_result": None},
    ),
    Case(
        "failed, with failed checks",
        "Not met: `test_total` failed.",
        {"test_result": "failed", "local_checks_passed": False},
    ),
    Case(
        "skipped, with failed checks",
        "Skipped here: `test_total` was skipped: needs a database; CI decides.",
        {"test_result": "skipped: needs a database", "local_checks_passed": False},
    ),
    Case(
        "claimed",
        "Claimed: `test_total` passed; the checks did not.",
        {"local_checks_passed": False},
    ),
    Case(
        "claimed, by an unchanged test",
        "Claimed: `test_total` passed; the checks did not.",
        {"local_checks_passed": False, "test_changed": False},
    ),
    Case(
        "unchanged",
        "Checked: `test_total` passed (unchanged on this branch).",
        {"test_changed": False},
    ),
    Case("checked", "Checked: `test_total` passed."),
    Case(
        "checked, by a bare test name",
        "Checked: `test_total` passed.",
        {"named_test": "test_total"},
    ),
)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_each_kind_of_evidence_keeps_its_line(case: Case) -> None:
    """Each kind of evidence gives its own line, word for word, under the criterion it was read for."""
    given = {**PASSED, **case.given}

    answer = criterion_evidence(3, TEXT, **given)  # type: ignore[arg-type]

    assert answer == CriterionEvidence(n=3, text=TEXT, evidence=case.line)


def test_the_evidence_steps_stay_within_complexity_ten() -> None:
    """The document, the test's result and a pass are judged apart, and no function in the file is tangled."""
    tree = ast.parse(pathlib.Path(lifecycle.__file__).read_text(encoding="utf-8"))
    functions = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]

    assert {"_document_line", "_test_line", "_passed_line"} <= {node.name for node in functions}
    assert [(node.name, complexity(node)) for node in functions if complexity(node) > 10] == []
