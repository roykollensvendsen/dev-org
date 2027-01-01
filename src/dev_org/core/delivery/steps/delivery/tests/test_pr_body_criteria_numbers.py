"""Each criterion in a delivery's pull request is numbered once, and its maker named (issue #1445).

An issue often numbers its own criteria ("1. Foo"), and dev-org numbers each
one again, so every pull request showed "- [x] 1. 1. Foo" on the owner's phone.
Its "Made by:" line also printed "unknown" where the model was not known.
"""

from __future__ import annotations

from dev_org.core.delivery.steps.delivery.pr_body import PrBodyMixin
from dev_org.model.board.lifecycle import OUTCOME_COMPLETE, AttemptOutcome, CriterionEvidence


class _Writer(PrBodyMixin):
    """The body writer with a fixed engine and model, and no git to read."""

    def __init__(self, model: str = "claude-opus-5-5") -> None:
        self.engine_name, self.model, self.session_id = "claude-code", model, "ses-1"

    def _git(self, *args: str) -> str:
        del args  # no git in this test
        return ""

    def _changed_paths(self, branch: str) -> list[str]:
        del branch  # no git in this test
        return []

    def criteria_lines(self, *texts: str) -> list[str]:
        """The criterion lines of a body built from criteria with ``texts``."""
        evidence = tuple(
            CriterionEvidence(n=n, text=text, evidence="Checked: tests/test_x.py::test_y passed.")
            for n, text in enumerate(texts, start=1)
        )
        outcome = AttemptOutcome(kind=OUTCOME_COMPLETE, evidence=evidence)
        return [line for line in self._criteria_part(outcome) if line.startswith("- [")]

    def made_by(self) -> str:
        """The body's ``Made by:`` line."""
        lines = self._details_part(number="1445", branch="b", verified_head="abc", budget_s=60)
        return next(line for line in lines if line.startswith("- Made by:"))


def test_a_criterion_numbered_by_its_issue_shows_its_number_once() -> None:
    """AC1: "1. Foo" reads "1. Foo", never "1. 1. Foo"."""
    assert _Writer().criteria_lines("1. Foo", "2. Bar") == ["- [x] 1. Foo.", "- [x] 2. Bar."]


def test_a_criterion_without_a_number_gets_dev_orgs_number() -> None:
    """AC1: "Foo" reads "1. Foo", as before."""
    assert _Writer().criteria_lines("Foo", "Bar") == ["- [x] 1. Foo.", "- [x] 2. Bar."]


def test_a_number_inside_the_words_is_kept() -> None:
    """Only a leading number is the issue's own; "Keep 3. items" stays whole."""
    assert _Writer().criteria_lines("Keep 3. items") == ["- [x] 1. Keep 3. items."]


def test_made_by_names_a_known_model() -> None:
    """AC2: a model the session reported is named."""
    assert _Writer("claude-opus-5-5").made_by() == "- Made by: claude-code, claude-opus-5-5, session ses-1."


def test_made_by_leaves_an_unknown_model_out() -> None:
    """AC3: an unknown model is left out rather than printed as "unknown"."""
    assert _Writer("unknown").made_by() == "- Made by: claude-code, session ses-1."
    assert _Writer("").made_by() == "- Made by: claude-code, session ses-1."
