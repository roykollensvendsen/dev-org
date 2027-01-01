"""A documentation criterion is checked by the text the branch head holds (t-GH-1265)."""

from __future__ import annotations

from dev_org.core.delivery.checks.doc_criteria import branch_file_reader
from dev_org.model.board.lifecycle import CriterionEvidence, criterion_evidence
from dev_org.model.results.verdicts import NamedDocument, named_document

SKILL = "skills/dev-org-backlog/SKILL.md"
SKILL_TEXT = "# Backlog\n\n## Splitting an epic\n\nName every child\nwith its epic.\n"


def _evidence(
    named: str | None,
    files: dict[str, str],
    *,
    passed: bool = True,
    test_result: str | None = None,
    test_changed: bool = False,
) -> CriterionEvidence:
    return criterion_evidence(
        3,
        "The skill gains a section on splitting an epic.",
        report_present=True,
        named_test=named,
        junit_present=True,
        test_result=test_result,
        test_changed=test_changed,
        local_checks_passed=passed,
        read_file=files.get,
    )


def test_a_named_file_holding_the_phrase_checks_the_criterion() -> None:
    line = _evidence(f'{SKILL} "Name every child with its epic"', {SKILL: SKILL_TEXT})

    assert line.evidence == f'Checked: "Name every child with its epic" is in {SKILL}.'
    assert line.ticked


def test_a_named_file_is_only_claimed_when_the_checks_failed() -> None:
    line = _evidence(f'{SKILL}: "Splitting an epic"', {SKILL: SKILL_TEXT}, passed=False)

    assert line.evidence.startswith('Claimed: "Splitting an epic" is in')
    assert not line.ticked


def test_a_named_file_lacking_the_phrase_is_not_met() -> None:
    line = _evidence(f'{SKILL} "Merging an epic"', {SKILL: SKILL_TEXT})

    assert line.evidence == f'Not met: "Merging an epic" is not in {SKILL}.'
    assert not line.ticked


def test_a_named_file_missing_from_the_head_is_not_met() -> None:
    line = _evidence(f'{SKILL} "Splitting an epic"', {})

    assert line.evidence == f'Not met: "Splitting an epic" is not in {SKILL}.'


def test_a_criterion_naming_neither_test_nor_file_has_no_evidence() -> None:
    assert _evidence(None, {SKILL: SKILL_TEXT}).evidence == "Not met: no evidence was named."


def test_a_test_named_criterion_is_judged_as_before() -> None:
    named = "tests/test_backlog.py::test_split_names_the_epic"

    assert named_document(named) is None
    passed = _evidence(named, {}, test_result="passed", test_changed=True)
    failed = _evidence(named, {}, test_result="failed", test_changed=True)
    absent = _evidence(named, {})
    assert passed.evidence == "Checked: `test_split_names_the_epic` passed."
    assert failed.evidence == "Not met: `test_split_names_the_epic` failed."
    assert absent.evidence == "Not met: `test_split_names_the_epic` was not found."


def test_the_named_document_reads_plain_and_curly_quotes() -> None:
    assert named_document('docs/guide.md "Run it"') == NamedDocument("docs/guide.md", "Run it")
    assert named_document("docs/guide.md::“Run it”") == NamedDocument("docs/guide.md", "Run it")
    assert named_document("docs/guide.md") is None


def test_the_branch_reader_reads_the_head_and_misses_a_missing_file() -> None:
    def git(*args: str) -> str:
        assert args[0] == "show"
        if args[1] == f"feature:{SKILL}":
            return SKILL_TEXT
        raise RuntimeError(args[1])

    read = branch_file_reader(git, "feature")

    assert read(SKILL) == SKILL_TEXT
    assert read("docs/none.md") is None
