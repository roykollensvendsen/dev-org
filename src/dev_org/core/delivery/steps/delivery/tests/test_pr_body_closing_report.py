"""A pull request body carries the engine's closing report and checks against it (issue #3760).

The engine wrote its measured numbers only in its session's last message, so
they never reached the pull request, and a criterion asking the body to state
them was ticked by an unrelated test.
"""

from __future__ import annotations

from datetime import UTC, datetime

from dev_org.core.delivery.steps.delivery.closing_report import (
    CLOSING_CAP,
    HEADING,
    MARK,
    NOT_STATED,
    against_closing,
)
from dev_org.core.delivery.steps.delivery.pr_body import PrBodyMixin, PrFacts
from dev_org.model.board.lifecycle import CriterionEvidence, attempt_outcome

_STATE = "The PR body states the shortcuts before and after."
_TESTED = "Checked: tests/test_x.py::test_unrelated passed."
_REPORT = "Shortcuts before: 12, after: 3.\n## Moves\nmoved two functions"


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

    def body(self, facts: PrFacts) -> str:
        """The whole pull request body for ``facts``."""
        return self._pr_body(facts, report=None, budget_s=600)


def _body(closing: str) -> str:
    """The body of a made-up delivery whose engine left ``closing`` as its last message."""
    evidence = (
        CriterionEvidence(n=1, text=_STATE, evidence=_TESTED),
        CriterionEvidence(n=2, text="The tool runs.", evidence=_TESTED),
    )
    outcome = attempt_outcome(evidence=against_closing(evidence, closing))
    facts = PrFacts("GH-1", "b", "T", {}, "abc", outcome, closing=closing)
    return _Writer().body(facts)


def test_the_engines_closing_report_goes_into_the_body_marked_as_its_words() -> None:
    """AC1/AC3: the last message sits under its own heading, marked, and quoted block by block."""
    body = _body(_REPORT)
    quoted = "> Shortcuts before: 12, after: 3.\n\n> ## Moves\n\n> moved two functions\n"
    assert f"{HEADING}\n{MARK}\n\n{quoted}" in body
    assert "\n## Moves" not in body  # quoted, so it never reads as a heading of the layout
    assert f"- [x] 1. {_STATE}" in body


def test_a_state_criterion_stays_unticked_without_a_closing_report() -> None:
    """AC2/AC3: no report leaves the criterion unticked, whatever test the engine named."""
    body = _body("")
    assert HEADING not in body
    assert f"- [ ] 1. {_STATE}\n      {NOT_STATED}" in body
    assert "- [x] 2. The tool runs." in body


def test_a_long_closing_report_is_capped() -> None:
    """AC1: the message is capped in size."""
    body = _body("x" * (CLOSING_CAP * 2))
    assert "x" * CLOSING_CAP in body
    assert "x" * (CLOSING_CAP + 1) not in body


_WRAPPED = (
    "Done. The interfaces now reach the quality measure through\none door.\n\n"
    "**What changed**\n- **The area list:** I counted the direct imports per\n  area; quality was first.\n"
    "- The ceiling test fails above 165.\n\nNumbers before and after: 196, now 165."
)


def test_a_wrapped_closing_report_passes_the_broken_line_check() -> None:
    """On 24 December a wrapped report failed this check; complete deliveries opened as drafts and closed."""
    import importlib.util  # noqa: PLC0415 - the host's script is loaded by path, as the runner runs it
    from pathlib import Path  # noqa: PLC0415

    script = Path(__file__).resolve().parents[7] / "scripts" / "check_pr_body.py"
    spec = importlib.util.spec_from_file_location("check_pr_body", script)
    assert spec is not None
    assert spec.loader is not None
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    body = _body(_WRAPPED)
    assert check.broken_lines(body) == []
    assert "> Done. The interfaces now reach the quality measure through one door." in body
    assert "> - **The area list:** I counted the direct imports per area; quality was first." in body
