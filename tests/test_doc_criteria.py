"""A documentation criterion is checked by the text its branch adds (issue #989)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.doc_criteria import diff_adds_text, doc_criterion_or, doc_target
from dev_org.core.lifecycle import CriterionEvidence, criterion_evidence

if TYPE_CHECKING:
    from collections.abc import Callable

SPEC = "spec/surfaces/board-and-issues.md"
DOC_CRITERION = "`spec/surfaces/board-and-issues.md` holds the section `## Doc criteria`."
SPEC_DIFF = """diff --git a/spec/surfaces/board-and-issues.md b/spec/surfaces/board-and-issues.md
--- a/spec/surfaces/board-and-issues.md
+++ b/spec/surfaces/board-and-issues.md
@@ -10,0 +11,2 @@
+## Doc criteria
+A criterion naming a file is read from its text.
"""


def _untested(text: str) -> CriterionEvidence:
    """The line a criterion gets when the engine named no test for it."""
    return criterion_evidence(
        1,
        text,
        report_present=True,
        named_test=None,
        junit_present=True,
        test_result=None,
        test_changed=False,
        local_checks_passed=True,
    )


def _diffs(by_path: dict[str, str]) -> tuple[Callable[[str, str], str], list[tuple[str, str]]]:
    """A stand-in for the branch's diff, recording which files were asked for."""
    asked: list[tuple[str, str]] = []

    def branch_diff(branch: str, path: str) -> str:
        asked.append((branch, path))
        return by_path.get(path, "")

    return branch_diff, asked


def test_doc_criterion_met_when_branch_adds_the_text() -> None:
    branch_diff, asked = _diffs({"spec/surfaces/board-and-issues.md": SPEC_DIFF})
    item = doc_criterion_or(_untested(DOC_CRITERION), branch_diff, "t-GH-989", checks_passed=True)
    assert item.ticked
    assert (
        item.evidence == "Checked: the branch adds `## Doc criteria` to `spec/surfaces/board-and-issues.md`."
    )
    assert asked == [("t-GH-989", "spec/surfaces/board-and-issues.md")]


def test_doc_criterion_names_a_rule_without_quotes() -> None:
    text = "dev-org-specification.md gains the rule GIT-R40 for documentation criteria."
    assert doc_target(text) == ("dev-org-specification.md", "GIT-R40")
    branch_diff, _ = _diffs({"dev-org-specification.md": "+++ b/x\n+- **GIT-R40** A doc criterion.\n"})
    item = doc_criterion_or(_untested(text), branch_diff, "b", checks_passed=True)
    assert item.evidence == "Checked: the branch adds `GIT-R40` to `dev-org-specification.md`."


def test_doc_criterion_not_met_when_text_is_missing() -> None:
    other = SPEC_DIFF.replace("## Doc criteria", "## Something else")
    branch_diff, _ = _diffs({"spec/surfaces/board-and-issues.md": other})
    item = doc_criterion_or(_untested(DOC_CRITERION), branch_diff, "b", checks_passed=True)
    assert not item.ticked
    assert (
        item.evidence
        == "Not met: the branch adds no `## Doc criteria` to `spec/surfaces/board-and-issues.md`."
    )


def test_doc_criterion_text_only_removed_is_not_met() -> None:
    removed = "--- a/spec/x.md\n+++ b/spec/x.md\n@@ -3 +2,0 @@\n-## Doc criteria\n"
    assert not diff_adds_text(removed, "## Doc criteria")


def test_doc_criterion_claimed_when_checks_failed() -> None:
    branch_diff, _ = _diffs({"spec/surfaces/board-and-issues.md": SPEC_DIFF})
    item = doc_criterion_or(_untested(DOC_CRITERION), branch_diff, "b", checks_passed=False)
    assert not item.ticked
    assert item.evidence.startswith("Claimed: the branch adds `## Doc criteria`")


def test_code_criterion_still_checked_by_its_test() -> None:
    text = "The runner retries a failed push once."
    assert doc_target(text) is None
    tested = criterion_evidence(
        2,
        text,
        report_present=True,
        named_test="tests/test_push.py::test_retry_once",
        junit_present=True,
        test_result="passed",
        test_changed=True,
        local_checks_passed=True,
    )
    branch_diff, asked = _diffs({})
    item = doc_criterion_or(tested, branch_diff, "b", checks_passed=True)
    assert item == tested
    assert item.evidence == "Checked: `test_retry_once` passed."
    assert asked == []


def test_code_criterion_with_failed_test_stays_not_met() -> None:
    text = "The runner retries a failed push once."
    tested = criterion_evidence(
        3,
        text,
        report_present=True,
        named_test="tests/test_push.py::test_retry_once",
        junit_present=True,
        test_result="failed",
        test_changed=True,
        local_checks_passed=True,
    )
    branch_diff, _ = _diffs({})
    assert doc_criterion_or(tested, branch_diff, "b", checks_passed=True) == tested
