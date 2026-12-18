"""The PR body's evidence lines and the one outcome record (GIT-R14/R15/R19).

Under each criterion stands one evidence line, and a box is ticked only
when that line starts ``Checked:``. The status line, the ticks, the draft
flag, the labels and the last line all come from the single
``AttemptOutcome`` record, so they cannot disagree; every end of an
attempt leaves GitHub in exactly one of the states of GIT-R19.
"""

from __future__ import annotations

import pytest

from dev_org.core.lifecycle import (
    LABEL_NEEDS_HUMAN,
    LABEL_NEEDS_SPLIT,
    LABEL_PARTIAL,
    OUTCOME_COMPLETE,
    AttemptOutcome,
    CriterionEvidence,
    attempt_outcome,
    criterion_evidence,
)
from dev_org.core.verdicts import CriterionVerdict, VerdictKind, tick_criteria_in_body

NAMED = "tests/test_cart.py::test_cart_total_includes_shipping"


@pytest.mark.parametrize(
    ("given", "line", "ticked"),
    [
        pytest.param(
            {
                "report_present": True,
                "named_test": NAMED,
                "junit_present": True,
                "test_result": "passed",
                "test_changed": True,
                "local_checks_passed": True,
            },
            "Checked: `test_cart_total_includes_shipping` passed.",
            True,
            id="checked",
        ),
        pytest.param(
            {
                "report_present": True,
                "named_test": NAMED,
                "junit_present": True,
                "test_result": "passed",
                "test_changed": True,
                "local_checks_passed": False,
            },
            "Claimed: `test_cart_total_includes_shipping` passed; the checks did not.",
            False,
            id="claimed",
        ),
        pytest.param(
            {
                "report_present": True,
                "named_test": NAMED,
                "junit_present": True,
                "test_result": "failed",
                "test_changed": True,
                "local_checks_passed": False,
            },
            "Not met: `test_cart_total_includes_shipping` failed.",
            False,
            id="not-met-failed",
        ),
        pytest.param(
            {
                "report_present": True,
                "named_test": NAMED,
                "junit_present": True,
                "test_result": None,
                "test_changed": True,
                "local_checks_passed": True,
            },
            "Skipped here: `test_cart_total_includes_shipping` was skipped: "
            "the local run did not report it; CI decides.",
            False,
            id="changed-test-not-in-results-ci-decides",
        ),
        pytest.param(
            {
                "report_present": True,
                "named_test": NAMED,
                "junit_present": True,
                "test_result": None,
                "test_changed": False,
                "local_checks_passed": True,
            },
            "Not met: `test_cart_total_includes_shipping` was not found.",
            False,
            id="not-met-not-in-results",
        ),
        pytest.param(
            {
                "report_present": True,
                "named_test": NAMED,
                "junit_present": True,
                "test_result": "passed",
                "test_changed": False,
                "local_checks_passed": True,
            },
            "Checked: `test_cart_total_includes_shipping` passed; this branch did not change it.",
            True,
            id="checked-already-on-main",
        ),
        pytest.param(
            {
                "report_present": True,
                "named_test": None,
                "junit_present": True,
                "test_result": None,
                "test_changed": False,
                "local_checks_passed": True,
            },
            "Not met: no evidence was named.",
            False,
            id="not-met-no-evidence-named",
        ),
        pytest.param(
            {
                "report_present": False,
                "named_test": None,
                "junit_present": True,
                "test_result": None,
                "test_changed": False,
                "local_checks_passed": True,
            },
            "Unknown: the engine left no report.",
            False,
            id="unknown-no-report",
        ),
        pytest.param(
            {
                "report_present": True,
                "named_test": NAMED,
                "junit_present": False,
                "test_result": None,
                "test_changed": True,
                "local_checks_passed": False,
            },
            "Unknown: the checks name no tests.",
            False,
            id="unknown-checks-name-no-tests",
        ),
    ],
)
def test_each_evidence_row_of_git_r14(given: dict[str, object], line: str, *, ticked: bool) -> None:
    """Each row of the GIT-R14 table writes its line, ticked only for Checked.

    The line shows the test's name, the part after ``::`` -- the file path
    the report named it by never appears.
    """
    evidence = criterion_evidence(1, "The cart total includes shipping.", **given)  # type: ignore[arg-type]

    assert evidence.evidence == line
    assert evidence.ticked is ticked
    assert evidence.text == "The cart total includes shipping."
    assert "test_cart.py" not in evidence.evidence


CHECKED = CriterionEvidence(
    n=1, text="The cart total includes shipping.", evidence="Checked: `test_cart_total` passed."
)
NOT_MET = CriterionEvidence(
    n=1, text="The cart total includes shipping.", evidence="Not met: no evidence was named."
)


@pytest.mark.parametrize(
    ("given", "complete", "draft", "labels"),
    [
        pytest.param(
            {"evidence": (CHECKED,)},
            True,
            False,
            (),
            id="complete-all-checked",
        ),
        pytest.param(
            {},
            True,
            False,
            (),
            id="complete-no-criteria-named",
        ),
        pytest.param(
            {"evidence": (CHECKED,), "partial_reason": "the delivery ran out of time"},
            False,
            True,
            (LABEL_PARTIAL, LABEL_NEEDS_SPLIT),
            id="partial-out-of-time-even-all-checked",
        ),
        pytest.param(
            {"evidence": (CHECKED,), "checks_failed": True},
            False,
            True,
            (LABEL_PARTIAL,),
            id="failed-local-checks",
        ),
        pytest.param(
            {"evidence": (NOT_MET,)},
            False,
            True,
            (LABEL_PARTIAL,),
            id="failed-criterion-not-checked",
        ),
        pytest.param(
            {"evidence": (CHECKED,), "stopped": True},
            False,
            True,
            (LABEL_PARTIAL, LABEL_NEEDS_HUMAN),
            id="stopped-by-the-operator",
        ),
    ],
)
def test_every_attempt_end_leaves_exactly_one_state_of_git_r19(
    given: dict[str, object], labels: tuple[str, ...], *, complete: bool, draft: bool
) -> None:
    """One record decides draft, labels and leaving draft, together (GIT-R19).

    Complete is the only state that is not a draft, carries no label, and
    may be taken out of draft by dev-org; every other state is a draft
    labelled ``partial`` (plus its own second label where the rule names
    one).
    """
    outcome = attempt_outcome(**given)  # type: ignore[arg-type]

    assert outcome.complete is complete
    assert outcome.draft is draft
    assert outcome.labels == labels
    assert outcome.may_take_out_of_draft is complete


def test_a_complete_word_with_unchecked_evidence_cannot_disagree() -> None:
    """A record built saying complete still reads its own evidence (GIT-R15).

    Completeness is derived from the evidence lines and the checks, never
    from the kind word alone, so a hand-built or stale record cannot make
    the status line, the ticks and the draft flag disagree.
    """
    outcome = AttemptOutcome(kind=OUTCOME_COMPLETE, evidence=(NOT_MET,))

    assert outcome.complete is False
    assert outcome.draft is True
    assert outcome.labels == (LABEL_PARTIAL,)
    assert outcome.may_take_out_of_draft is False

    failed_checks = AttemptOutcome(kind=OUTCOME_COMPLETE, evidence=(CHECKED,), checks_failed=True)
    assert failed_checks.complete is False
    assert failed_checks.draft is True


def test_after_a_merge_dev_org_ticks_the_checked_criteria_and_no_other():
    """A merged PR ticks each checked criterion and no other (GIT-R24 step 2).

    After a merge dev-org ticks exactly the boxes the PR showed as checked,
    matched by number; a ``Not met`` verdict leaves its box standing. So a
    closed issue reads its real state, and the box is driven by the evidence,
    never by a box a person ticked in the issue.
    """
    body = "## Acceptance criteria\n- [ ] One is met\n- [ ] Two is not\n"
    verdicts = (
        CriterionVerdict(1, "One is met", VerdictKind.CHECKED, "Checked: `test_one` passed."),
        CriterionVerdict(2, "Two is not", VerdictKind.NOT_MET, "Not met: no evidence was named."),
    )

    ticked = tick_criteria_in_body(body, verdicts)

    assert "- [x] One is met" in ticked
    assert "- [ ] Two is not" in ticked
