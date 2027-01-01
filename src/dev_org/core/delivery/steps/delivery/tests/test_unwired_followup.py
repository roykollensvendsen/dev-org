"""A delivery that leaves its feature unwired files the follow-up (issue #1454).

Twice on 17 Dec a delivery built a feature, said in its report that nothing
called it yet, and closed its issue on merge. These tests show that such a
report files a "Wire in" issue and writes ``delivery.unwired_followup``, that
the pull request then keeps the issue open, and that the engine's prompt says
a criterion is met only in the real flow.
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[7] / "scripts"))

import check_pr_body

from dev_org.adapters.agents.report_shape import REPORT_REMINDER, REPORT_SHAPE, WIRED_RULE
from dev_org.core.delivery.steps.delivery.engine_report import EngineReport
from dev_org.core.delivery.steps.delivery.pr_body import PrFacts
from dev_org.core.delivery.steps.delivery.tests.test_pr_body_refused import CHECKED, VERIFICATION, _Writer
from dev_org.core.delivery.steps.delivery.unwired import UNWIRED_EVENT, unwired_sentences
from dev_org.model.board.lifecycle import attempt_outcome

ROOT = pathlib.Path(__file__).resolve().parents[7]

#: The report of issue #1452's delivery, as it was written on 17 December.
UNWIRED_REPORT = EngineReport(
    intent=("A delivery now gets a review step before its pull request opens.",),
    changed=("A new review step reads the diff and names its faults.",),
    weak_points=("The review step is built but not yet wired into the delivery; issue #1453 connects it.",),
    criteria={"1": "tests/test_review.py::test_review"},
)

WIRED_REPORT = EngineReport(
    intent=("The cart shows its total before checkout.",),
    changed=("The checkout page now calls the total.",),
    weak_points=("Shipping is read from one fixed table.",),
)


class _Board(_Writer):
    """The body writer with a gateway that records the issues it files."""

    def __init__(self) -> None:
        """Start with no filed issues."""
        super().__init__()
        self.filed: list[dict[str, object]] = []
        self.gateway = self

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Record one issue and return its number."""
        self.filed.append({"title": title, "body": body, "labels": labels, "milestone": milestone})
        return "1460"

    def deliver(self, report: EngineReport) -> str:
        """Run the follow-up step and write the body, as the runner does."""
        outcome = attempt_outcome(evidence=(CHECKED,))
        self._wire_in = self._unwired("GH-1452", "A delivery gets a review step", report, outcome)
        return self._pr_body(
            PrFacts(
                external_id="GH-1452",
                branch="deliver/GH-1452",
                title="A delivery gets a review step",
                verification=VERIFICATION,
                verified_head="abc1234",
                outcome=outcome,
            ),
            report=report,
            budget_s=600,
        )


def test_an_unwired_report_files_the_wire_in_followup() -> None:
    """AC1: the recorded report files "Wire in: <title>" with the parent's criteria and the event."""
    board = _Board()

    body = board.deliver(UNWIRED_REPORT)

    (issue,) = board.filed
    assert issue["title"] == "Wire in: A delivery gets a review step"
    assert "- [ ] 1. The cart shows its total" in str(issue["body"])
    assert "not yet wired into the delivery" in str(issue["body"])
    (event,) = [e for e in board.events if e["event_type"] == UNWIRED_EVENT]
    assert event["payload"] == {
        "issue": "GH-1452",
        "followup": "1460",
        "sentences": [UNWIRED_REPORT.weak_points[0]],
    }
    assert "Issue #1460 wires it in" in body


def test_a_wired_report_files_nothing_and_closes() -> None:
    """AC1/AC2: a report that says nothing of the kind files no issue and keeps ``Closes``."""
    board = _Board()

    body = board.deliver(WIRED_REPORT)

    assert board.filed == []
    assert body.endswith("Closes #1452")


def test_the_unwired_body_says_part_of_and_passes_the_check() -> None:
    """AC2: the body ends ``Part of #N`` with no ``Closes`` line, and CI's body check accepts it."""
    body = _Board().deliver(UNWIRED_REPORT)

    assert body.endswith("Part of #1452, which stays open.")
    assert "Closes #" not in body
    assert check_pr_body.faults(body)[0] == []


def test_the_phrases_that_count_as_unwired() -> None:
    """AC1: "not yet called", "not connected" and "unwired" are read; a wired sentence is not."""
    report = EngineReport(
        weak_points=(
            "Nothing calls the new helper yet.",
            "The view is not connected to the trace.",
            "The function is not yet called from the runner.",
            "Every caller now passes the budget.",
        )
    )

    assert len(unwired_sentences(report)) == 3
    assert unwired_sentences(None) == ()


def test_the_engine_prompt_says_a_criterion_is_met_only_in_the_real_flow() -> None:
    """AC3: the report instruction both engines are shown carries the wired rule."""
    assert "met only when the feature runs in the real flow" in WIRED_RULE
    assert "not yet wired in" in WIRED_RULE
    assert WIRED_RULE in REPORT_SHAPE
    assert WIRED_RULE in REPORT_REMINDER
    for adapter in ("claude_code.py", "acp/directive.py"):
        assert "{REPORT_SHAPE}" in (ROOT / "src" / "dev_org" / "adapters" / "agents" / adapter).read_text()
