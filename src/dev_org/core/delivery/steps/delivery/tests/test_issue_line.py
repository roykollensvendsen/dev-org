"""A pull request's text closes its issue or leaves it open, never both (issue #3307)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from dev_org.core.delivery.steps.delivery.pr_body import PrFacts
from dev_org.core.delivery.steps.delivery.tests.test_pr_body import CHECKS_PASSED, _TitleWriter
from dev_org.core.merge.drafts import ready_on_ci
from dev_org.model.board import issue_line
from dev_org.model.board.lifecycle import AttemptOutcome, CriterionEvidence, attempt_outcome

CHECKED = CriterionEvidence(n=1, text="It works.", evidence="Checked: `test_it` passed.")
CLAIMED = CriterionEvidence(n=1, text="It works.", evidence="Claimed: `test_it` passed; the checks did not.")
OPEN = CriterionEvidence(n=2, text="It is fast.", evidence="Not met: no evidence was named.")
LATE = "the delivery ran out of time"
FINISHED = attempt_outcome(evidence=(CHECKED,))
CHECKS_RED = attempt_outcome(evidence=(CLAIMED,), checks_failed=True)
LATE_OPEN = attempt_outcome(evidence=(CHECKED, OPEN), partial_reason=LATE)
LATE_CHECKED = attempt_outcome(evidence=(CHECKED,), partial_reason=LATE)
LATE_NO_CRITERIA = attempt_outcome(partial_reason=LATE)
STOPPED = attempt_outcome(evidence=(OPEN,), stopped=True)
ISSUE_LINES = re.compile(r"^(?:Closes #3264|Part of #3264, which stays open\.)$", re.MULTILINE)


class _Writer(_TitleWriter):
    """The delivery runner's body writer, given how an attempt ended."""

    def body_for(self, outcome: AttemptOutcome) -> str:
        """The text the runner writes for an attempt with this outcome."""
        facts = PrFacts(
            external_id="GH-3264",
            branch="devorg/3264-x",
            title="Run only the tests a change touches",
            verification=CHECKS_PASSED,
            verified_head="abc1234",
            outcome=outcome,
        )
        return self._pr_body(facts, report=None, budget_s=600)


def _body(outcome: AttemptOutcome) -> tuple[_Writer, str]:
    """The writer and its text for an attempt with this outcome."""
    writer = _Writer()
    return writer, writer.body_for(outcome)


class _GreenDraft:
    """GitHub with one open draft whose checks all passed."""

    def __init__(self, body: str) -> None:
        self.body = body
        self.ready = False

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        del sha
        return {"tests": "success"}

    def pr_head(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "open", "merged": False, "head": "abc1234", "draft": True, "body": self.body}

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        del pr
        self.body = body

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        del pr, labels

    def mark_pr_ready(self, pr: str) -> None:
        del pr
        self.ready = True


def _turned_ready(body: str, criteria: dict[str, str]) -> str:
    """The text after the loop's look at a waiting draft found every check green."""
    github = _GreenDraft(body)
    draft = ready_on_ci.WaitingDraft(
        pr="3302", head="abc1234", criteria=criteria, closing_line=issue_line.last_lines("GH-3264")
    )
    assert ready_on_ci.look(github, draft, lambda _kind, _data: None) == ready_on_ci.READY
    assert github.ready
    return github.body


@pytest.mark.parametrize(
    ("outcome", "line"),
    [
        (FINISHED, "Closes #3264"),
        (CHECKS_RED, "Part of #3264, which stays open."),
        (LATE_OPEN, "Part of #3264, which stays open."),
        (LATE_CHECKED, "Part of #3264, which stays open."),
        (STOPPED, "Part of #3264, which stays open."),
    ],
)
def test_a_body_carries_exactly_one_issue_line(outcome: AttemptOutcome, line: str) -> None:
    """Each ending writes one line, and a draft proven by CI trades it for the closing one."""
    writer, body = _body(outcome)
    assert ISSUE_LINES.findall(body) == [line]
    assert writer.faults(body) == []
    ready = _turned_ready(body, {"1": "tests/test_x.py::test_it"})
    assert ISSUE_LINES.findall(ready) == ["Closes #3264"]
    assert issue_line.NOT_FINISHED not in ready
    assert writer.faults(ready) == []


@pytest.mark.parametrize(
    ("outcome", "asks"),
    [
        (LATE_OPEN, True),
        (LATE_NO_CRITERIA, True),
        (LATE_CHECKED, False),
        (CHECKS_RED, False),
        (STOPPED, False),
        (FINISHED, False),
    ],
)
def test_only_a_late_delivery_with_open_criteria_asks_for_a_split(
    outcome: AttemptOutcome, *, asks: bool
) -> None:
    """The split request needs both a late end and a criterion left open."""
    _, body = _body(outcome)
    assert ("Please split GH-3264" in body) is asks
    assert ("Needs you: a split." in body) is asks


@pytest.mark.parametrize("retry", [FINISHED, CHECKS_RED], ids=["passed-here", "passed-on-ci"])
def test_a_finished_redelivery_of_a_late_attempt_only_closes(retry: AttemptOutcome) -> None:
    """A late first attempt asks for a split; the finished retry says ``Closes`` and no more."""
    _, late = _body(LATE_OPEN)
    assert "Please split" in late
    _, body = _body(retry)
    # Even when GitHub still shows the late text, a green CI on proven criteria leaves none of it.
    for shown in (body, late):
        ready = _turned_ready(shown, {"1": "tests/test_x.py::test_it"})
        assert ISSUE_LINES.findall(ready) == ["Closes #3264"]
        assert ready.rstrip().endswith("Closes #3264")
        assert "split" not in ready
        assert "ran out of time" not in ready
        assert "stays open" not in ready


def test_a_body_with_both_lines_is_mended_to_closes_only() -> None:
    """The text PR #3302 carried, with both lines and a split request, keeps only ``Closes``."""
    _, late = _body(LATE_OPEN)
    both = f"{late}\n\nCloses #3264"
    assert ISSUE_LINES.findall(both) == ["Part of #3264, which stays open.", "Closes #3264"]
    ready = _turned_ready(both, {"1": "tests/test_x.py::test_it"})
    assert ISSUE_LINES.findall(ready) == ["Closes #3264"]
    assert "split" not in ready
    assert issue_line.NOT_FINISHED not in ready


def test_an_adopted_late_draft_never_closes_its_issue() -> None:
    """A late draft nobody recorded criteria for keeps its split request when CI is green."""
    _, late = _body(LATE_OPEN)
    ready = _turned_ready(late, {})
    assert ISSUE_LINES.findall(ready) == ["Part of #3264, which stays open."]
    assert "Please split GH-3264" in ready
    assert "2. It is fast." in ready


#: The delivery steps that write or rewrite a pull request's text.
_DELIVERY_STEPS = (
    *sorted(Path("src/dev_org/core/delivery/steps/delivery").glob("*.py")),
    Path("src/dev_org/core/merge/drafts/ready_on_ci.py"),
    Path("src/dev_org/core/merge/drafts/ready_on_ci_round.py"),
    Path("src/dev_org/core/merge/drafts/stranded_drafts.py"),
)
_HAND_WRITTEN_LINE = re.compile(r"(?:Closes|Part of) #\{")


def test_no_delivery_step_writes_its_own_issue_line() -> None:
    """Only the issue line module builds ``Closes #N`` or ``Part of #N``, so the two never meet."""
    writers = [str(path) for path in _DELIVERY_STEPS if _HAND_WRITTEN_LINE.search(path.read_text())]
    assert writers == []


def test_another_issues_line_is_left_alone() -> None:
    """Only the delivered issue's own lines are replaced; an epic named in the text stays."""
    text = issue_line.finished("## Intent\nWords.\n\nPart of #32\n\nPart of #3264\n", "Closes #3264")
    assert text == "## Intent\nWords.\n\nPart of #32\n\nCloses #3264"
