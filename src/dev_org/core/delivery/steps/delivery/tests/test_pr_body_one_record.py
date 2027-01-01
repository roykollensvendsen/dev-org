"""A pull request's status line, ticked boxes and last line come from one record (GIT-R15, issue #6627).

A merged pull request once said "complete", showed every criterion as not
done, and closed its issue anyway. The body builder now writes all three parts
from the attempt's outcome; these tests build a body for every kind of outcome
and read the three parts back from the text, so they can never disagree again.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dev_org.core.delivery.steps.delivery.pr_body import PrBodyMixin, PrFacts
from dev_org.model.board.lifecycle import (
    OUTCOME_COMPLETE,
    OUTCOME_PARTIAL,
    OUTCOME_STOPPED,
    AttemptOutcome,
    CriterionEvidence,
    attempt_outcome,
)

_CHECKED = "Checked: tests/test_x.py::test_x passed."
_NOT_CHECKED = "Not checked: no test named."
_CLOSES = "Closes #7"
_PART_OF = "Part of #7, which stays open."


class _Writer(PrBodyMixin):
    """The body writer for a made-up delivery, with no git to read."""

    engine_budget_s = 600
    engine_name, model, session_id = "claude-code", "claude-opus-5-5", "ses-1"

    def _now(self) -> datetime:
        return datetime(2026, 12, 24, 12, 0, tzinfo=UTC)

    def _git(self, *args: str) -> str:
        del args  # no git in this test
        return ""

    def _changed_paths(self, branch: str) -> list[str]:
        del branch  # no git in this test
        return []

    def body(self, outcome: AttemptOutcome) -> str:
        """The whole body for ``outcome``, its local checks passing unless the record says they failed."""
        verification: dict[str, object] = {
            "ran_any": True,
            "results": [{"command": "pytest", "passed": not outcome.checks_failed}],
        }
        facts = PrFacts("GH-7", "b", "T", verification, "abc1234", outcome)
        return self._pr_body(facts, report=None, budget_s=600)

    def opens_as_draft(self, outcome: AttemptOutcome) -> bool:
        """Whether the pull request for ``outcome`` opens as a draft, as the runner decides it."""
        return self._opens_as_draft(draft=outcome.draft)


def _evidence(boxes: str) -> tuple[CriterionEvidence, ...]:
    """One criterion per character, ``Checked`` where it is ``x``."""
    return tuple(
        CriterionEvidence(
            n=n, text=f"Criterion {n} holds.", evidence=_CHECKED if box == "x" else _NOT_CHECKED
        )
        for n, box in enumerate(boxes, start=1)
    )


#: Every kind of outcome the body builder accepts, with the edges of each.
OUTCOMES: dict[str, AttemptOutcome] = {
    "complete": attempt_outcome(evidence=_evidence("xx")),
    "complete, no criteria": attempt_outcome(),
    "partial out of time, some checked": attempt_outcome(evidence=_evidence("x "), partial_reason="time"),
    "partial out of time, all checked": attempt_outcome(evidence=_evidence("xx"), partial_reason="time"),
    "checks failed": attempt_outcome(evidence=_evidence("xx"), checks_failed=True),
    "criteria not checked": attempt_outcome(evidence=_evidence("x ")),
    "stopped": attempt_outcome(evidence=_evidence("xx"), stopped=True),
    # Records made by hand that claim complete while their own fields say otherwise.
    "complete kind, a box unticked": AttemptOutcome(kind=OUTCOME_COMPLETE, evidence=_evidence(" ")),
    "complete kind, checks failed": AttemptOutcome(
        kind=OUTCOME_COMPLETE, evidence=_evidence("x"), checks_failed=True
    ),
}


def _says_complete(body: str) -> bool:
    """Whether the body's status line, its first line, says complete."""
    return body.splitlines()[0].startswith("Status: complete.")


def _every_box_ticked(body: str) -> bool:
    """Whether no criterion box in the body is left unticked."""
    return "\n- [ ] " not in body


def _checks_passed(body: str) -> bool:
    """Whether the body's own record of the local checks says they passed."""
    return "`pytest`: passed" in body and "FAILED" not in body


def _ran_to_its_end(outcome: AttemptOutcome) -> bool:
    """Whether the attempt neither ran out of time nor was stopped, which stays unfinished whatever it checked."""
    return outcome.kind not in {OUTCOME_PARTIAL, OUTCOME_STOPPED}


@pytest.mark.parametrize("case", OUTCOMES)
def test_the_status_line_says_complete_only_when_every_box_is_ticked(case: str) -> None:
    """AC1: complete exactly when every box is ticked and the checks passed, for an attempt that ran to its end."""
    outcome = OUTCOMES[case]
    body = _Writer().body(outcome)
    finished = _every_box_ticked(body) and _checks_passed(body)

    assert _says_complete(body) == (finished and _ran_to_its_end(outcome))


@pytest.mark.parametrize("case", OUTCOMES)
def test_the_last_line_follows_the_status_line(case: str) -> None:
    """AC2: the last line closes the issue exactly when the status says complete, else keeps it open."""
    body = _Writer().body(OUTCOMES[case])
    last = body.rstrip().splitlines()[-1]

    assert last == (_CLOSES if _says_complete(body) else _PART_OF)


@pytest.mark.parametrize("case", OUTCOMES)
def test_only_a_complete_body_opens_out_of_draft(case: str) -> None:
    """AC3: a body opened out of draft says complete, and an outcome not complete opens as a draft."""
    outcome = OUTCOMES[case]
    writer = _Writer()
    body = writer.body(outcome)
    draft = writer.opens_as_draft(outcome)

    assert draft != _says_complete(body)
    assert draft or outcome.complete
