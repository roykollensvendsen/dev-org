"""A docs-only change runs every test that reads the decision records.

A pull request that changes only documents skips the test groups; the final
gate runs a short list of tests that read documents instead. PR #6331 added a
decision record with no ``How it is enforced:`` line, the list left out
``tests/test_decisions_enforced.py``, so the pull request went green and main
went red, and every delivery after it (PR #6334 first) failed on a record it
never touched.
"""

from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "checks.yml"
STEP_NAME = "name: Documents stay English and the reading tests still pass"
#: A test that opens the checkout's own ``decisions/`` folder.
READS_DECISIONS = re.compile(r"(?:ROOT|parents\[1\])\s*/\s*\"decisions\"")


def docs_only_tests(workflow: str) -> set[str]:
    """The test files the docs-only step of the final gate runs."""
    before_name = workflow.split(STEP_NAME, 1)[0]
    command = before_name.rsplit("uv run pytest", 1)[1]
    return set(re.findall(r"tests/[\w/]+\.py", command))


def tests_reading_decisions(root: pathlib.Path = ROOT) -> set[str]:
    """The shared test files that read the checkout's decision records."""
    return {
        path.relative_to(root).as_posix()
        for path in sorted((root / "tests").glob("test_*.py"))
        if READS_DECISIONS.search(path.read_text(encoding="utf-8"))
    }


def test_a_docs_only_change_runs_every_test_that_reads_the_decision_records() -> None:
    listed = docs_only_tests(WORKFLOW.read_text(encoding="utf-8"))
    readers = tests_reading_decisions()
    assert "tests/test_decisions_enforced.py" in readers
    assert readers <= listed, f"missing from the docs-only step: {sorted(readers - listed)}"


def test_the_list_is_read_from_the_docs_only_step() -> None:
    workflow = (
        "      - run: |\n"
        "          uv run pytest -q tests/test_a.py \\\n"
        "            tests/test_b.py\n"
        f"        {STEP_NAME}\n"
        "      - run: uv run pytest tests/test_later.py\n"
    )
    assert docs_only_tests(workflow) == {"tests/test_a.py", "tests/test_b.py"}
