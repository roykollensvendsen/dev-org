"""A delivery whose lint gate alone failed says so in its record (issue #6329).

PR #6326's record read "the test results could not be read", although its
JUnit file held 299 passing tests: ruff's ``Found 1 error.`` was read as
pytest's count of a failed test.
"""

from __future__ import annotations

from dev_org.core.merge.drafts import draft_body
from dev_org.model.board.lifecycle import attempt_outcome
from dev_org.model.results import junit_results

CHECK = "uv run --all-extras dev-org check"
LINT = "uv run ruff check src/dev_org/core/quality/trial.py"
FINDING = "src/dev_org/core/quality/trial.py:117:5: PLC0207 Accessing only the first element of `str.split()`"
_TAIL = [
    f"gate failed: {LINT}",
    FINDING,
    "Found 1 error.",
    "[*] 1 fixable with the `--fix` option.",
    "dev-org check: the checks failed",
    f"why: the gate `{LINT}` exited 1",
]


def _pr_6326(junit: list[dict[str, str]] | None) -> dict[str, object]:
    verification: dict[str, object] = {"results": [{"command": CHECK, "passed": False, "tail": _TAIL}]}
    return verification if junit is None else verification | {junit_results.JUNIT_FAILED: junit}


def test_a_lint_only_failure_like_pr_6326_names_the_lint_gate() -> None:
    """AC3: lint failed, the JUnit file names no failed test: the record names lint, never unread results."""
    facts = draft_body.ended_facts(_pr_6326([]), attempt_outcome(evidence=()))

    assert facts["local_checks"] == f"local checks: {LINT} failed"
    assert junit_results.UNREAD_RESULTS not in str(facts)
    assert facts["failing_tests"] == []
    assert facts["failed_check"] == CHECK


def test_a_linters_found_line_is_no_test_count() -> None:
    assert not junit_results.counted_failures([{"passed": False, "tail": ["Found 3 errors in 2 files"]}])
    assert junit_results.counted_failures([{"passed": False, "tail": ["1 failed, 10 passed in 2.00s"]}])
    assert junit_results.counted_failures([{"passed": False, "tail": ["=== 2 errors in 1.0s ==="]}])


def test_a_failed_check_that_names_no_gate_keeps_its_own_name() -> None:
    verification: dict[str, object] = {
        "results": [{"command": "ruff check .", "passed": False, "tail": ["E501 line too long"]}],
        junit_results.JUNIT_FAILED: [],
    }
    facts = draft_body.ended_facts(verification, attempt_outcome(evidence=()))
    assert facts["local_checks"] == "local checks: ruff check . failed"
