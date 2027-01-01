"""A documentation criterion is checked by the text the branch adds (t-GH-989)."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org.core.delivery.checks.doc_criteria import asks_for_test, doc_target, with_doc_evidence
from dev_org.model.board.lifecycle import CriterionEvidence, criterion_evidence

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

DOC_CRITERION = "`dev-org-specification.md` gains the section `Documentation criteria` and rule `GIT-R31`."
CODE_CRITERION = "The cart total includes shipping."

SPEC_DIFF = """\
diff --git a/dev-org-specification.md b/dev-org-specification.md
--- a/dev-org-specification.md
+++ b/dev-org-specification.md
@@ -10,0 +11,3 @@
+## Documentation criteria
+
+GIT-R31: a documentation criterion is checked by its text.
"""


def _fake_git(diffs: dict[str, str]) -> Callable[..., str]:
    def git(*args: str) -> str:
        if args == ("remote",):
            return "origin\n"
        if args[0] == "cat-file":
            return ""
        assert args[:3] == ("diff", "--unified=0", "origin/main...feature")
        return diffs.get(args[-1], "")

    return git


def _no_test_evidence(text: str) -> CriterionEvidence:
    """What the test-based reading gives when the engine named no real test."""
    return criterion_evidence(
        1,
        text,
        report_present=True,
        named_test="dev-org-specification.md::Documentation criteria",
        junit_present=True,
        test_result=None,
        test_changed=False,
        local_checks_passed=True,
    )


def test_a_criterion_naming_a_document_and_its_text_is_read_as_one() -> None:
    target = doc_target(DOC_CRITERION)

    assert target is not None
    assert target.files == ("dev-org-specification.md",)
    assert target.texts == ("Documentation criteria", "GIT-R31")
    assert doc_target(CODE_CRITERION) is None
    assert doc_target("`src/dev_org/core/delivery.py` returns `None`.") is None


def test_documentation_criterion_is_met_when_the_branch_adds_its_text() -> None:
    git = _fake_git({"dev-org-specification.md": SPEC_DIFF})

    line = with_doc_evidence(_no_test_evidence(DOC_CRITERION), git=git, branch="feature", passed=True)

    assert line.ticked
    assert line.evidence == (
        "Checked: `dev-org-specification.md` adds `Documentation criteria`; "
        "`dev-org-specification.md` adds `GIT-R31`."
    )


def test_documentation_criterion_is_not_met_when_its_text_is_missing() -> None:
    diff = SPEC_DIFF.replace("GIT-R31", "GIT-R30")
    git = _fake_git({"dev-org-specification.md": diff})

    line = with_doc_evidence(_no_test_evidence(DOC_CRITERION), git=git, branch="feature", passed=True)

    assert not line.ticked
    assert line.evidence == "Not met: `dev-org-specification.md` gains no `GIT-R31`."


def test_text_already_on_main_does_not_count_as_added() -> None:
    context_only = SPEC_DIFF.replace("+## Documentation criteria", " ## Documentation criteria")
    git = _fake_git({"dev-org-specification.md": context_only})

    line = with_doc_evidence(_no_test_evidence(DOC_CRITERION), git=git, branch="feature", passed=True)

    assert line.evidence == "Not met: `dev-org-specification.md` gains no `Documentation criteria`."


def test_documentation_criterion_is_only_claimed_when_the_checks_failed() -> None:
    git = _fake_git({"dev-org-specification.md": SPEC_DIFF})

    line = with_doc_evidence(_no_test_evidence(DOC_CRITERION), git=git, branch="feature", passed=False)

    assert not line.ticked
    assert line.evidence.startswith("Claimed: `dev-org-specification.md` adds")


def test_code_criterion_is_still_checked_by_its_test() -> None:
    def git(*_args: str) -> str:
        msg = "a code criterion never reads the diff"
        raise AssertionError(msg)

    checked = criterion_evidence(
        2,
        CODE_CRITERION,
        report_present=True,
        named_test="tests/test_cart.py::test_total_includes_shipping",
        junit_present=True,
        test_result="passed",
        test_changed=True,
        local_checks_passed=True,
    )
    missing = _no_test_evidence(CODE_CRITERION)

    assert with_doc_evidence(checked, git=git, branch="feature", passed=True) == checked
    assert with_doc_evidence(missing, git=git, branch="feature", passed=True) == missing


def _run(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def test_documentation_criterion_reads_a_real_branch_diff(tmp_path: Path) -> None:
    _run(tmp_path, "init", "-q", "-b", "main")
    _run(tmp_path, "config", "user.email", "test@example.invalid")
    _run(tmp_path, "config", "user.name", "Test")
    spec = tmp_path / "dev-org-specification.md"
    spec.write_text("# Spec\n", encoding="utf-8")
    _run(tmp_path, "add", "dev-org-specification.md")
    _run(tmp_path, "commit", "-q", "-m", "docs: start")
    _run(tmp_path, "switch", "-q", "-c", "feature")
    spec.write_text(spec.read_text(encoding="utf-8") + SPEC_DIFF.split("@@\n", 1)[1].replace("+", ""))
    _run(tmp_path, "commit", "-q", "-am", "docs: add the section")

    line = with_doc_evidence(
        _no_test_evidence(DOC_CRITERION),
        git=lambda *args: _run(tmp_path, *args),
        branch="feature",
        passed=True,
    )

    assert line.ticked


ISSUE_2235_CRITERION = (
    "Only changelog documents count as changelogs: names such as `CHANGELOG`, `CHANGELOG.md`, "
    "`CHANGES.rst`, `HISTORY.txt` or `NEWS` do, and source files such as `history.py`, "
    "`changes.py` or `news.py` do not. A test checks both kinds of name against the changelog pattern."
)


def _git_without_main_files(*args: str) -> str:
    """A git where main holds none of the named files and no diff is read."""
    if args == ("remote",):
        return "origin\n"
    if args[0] == "cat-file":
        msg = f"main has no {args[-1]}"
        raise RuntimeError(msg)
    msg = "an example file name never reads the diff"
    raise AssertionError(msg)


def test_example_file_names_of_issue_2235_get_no_documentation_verdict() -> None:
    line = _no_test_evidence(ISSUE_2235_CRITERION)
    expected = ("src/dev_org/core/delivery/steps/delivery/messages.py", "tests/test_merge_conflicts.py")

    judged = with_doc_evidence(
        line, git=_git_without_main_files, branch="feature", passed=True, expected=expected
    )

    assert judged == line
    assert "gains no" not in judged.evidence


def test_a_document_neither_expected_nor_on_main_is_an_example() -> None:
    criterion = "Names such as `HISTORY.txt` hold the word `History`."
    line = _no_test_evidence(criterion)

    assert with_doc_evidence(line, git=_git_without_main_files, branch="feature", passed=True) == line


def test_an_expected_document_is_still_judged_by_the_diff() -> None:
    git = _fake_git({"docs/new-guide.md": "+++ b/docs/new-guide.md\n+## Guide\n"})
    criterion = "`docs/new-guide.md` gains the section `Guide`."

    def fake(*args: str) -> str:
        if args[0] == "cat-file":
            msg = "main has no such file"
            raise RuntimeError(msg)
        return git(*args)

    line = with_doc_evidence(
        _no_test_evidence(criterion), git=fake, branch="feature", passed=True, expected=("docs/new-guide.md",)
    )

    assert line.evidence == "Checked: `docs/new-guide.md` adds `Guide`."


def test_a_criterion_asking_for_a_test_is_judged_by_that_test() -> None:
    criterion = "`dev-org-specification.md` gains the rule `GIT-R31`. A test checks the rule is read."
    line = _no_test_evidence(criterion)
    git = _fake_git({"dev-org-specification.md": SPEC_DIFF})

    judged = with_doc_evidence(line, git=git, branch="feature", passed=True)

    assert judged == line
    assert asks_for_test(criterion)
    assert not asks_for_test(DOC_CRITERION)
