"""Each criterion in a delivery's pull request is numbered once (issue #1445).

An issue often numbers its own criteria ("1. Foo"), and dev-org numbers each
one again, so every pull request showed "- [x] 1. 1. Foo" on the owner's phone.
"""

from __future__ import annotations

from dev_org.core.delivery.pr_body import PrBodyMixin
from dev_org.core.lifecycle import OUTCOME_COMPLETE, AttemptOutcome, CriterionEvidence


def _criteria_lines(*texts: str) -> list[str]:
    """The criterion lines of a body built from criteria with ``texts``."""
    evidence = tuple(
        CriterionEvidence(n=n, text=text, evidence="Checked: tests/test_x.py::test_y passed.")
        for n, text in enumerate(texts, start=1)
    )
    outcome = AttemptOutcome(kind=OUTCOME_COMPLETE, evidence=evidence)
    return [line for line in PrBodyMixin()._criteria_part(outcome) if line.startswith("- [")]


def test_a_criterion_numbered_by_its_issue_shows_its_number_once() -> None:
    """AC1: "1. Foo" reads "1. Foo", never "1. 1. Foo"."""
    assert _criteria_lines("1. Foo", "2. Bar") == ["- [x] 1. Foo.", "- [x] 2. Bar."]


def test_a_criterion_without_a_number_gets_dev_orgs_number() -> None:
    """AC1: "Foo" reads "1. Foo", as before."""
    assert _criteria_lines("Foo", "Bar") == ["- [x] 1. Foo.", "- [x] 2. Bar."]


def test_a_number_inside_the_words_is_kept() -> None:
    """Only a leading number is the issue's own; "Keep 3. items" stays whole."""
    assert _criteria_lines("Keep 3. items") == ["- [x] 1. Keep 3. items."]
