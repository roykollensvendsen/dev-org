"""A criterion the engine says is unmet, or whose limit nobody measured, is never ticked (issue #2430).

PR #2427 (issue #2425) merged "3 of 3 criteria met" while its own reviewer
section said the first criterion was not met: the stats command took 42
seconds against a limit of 20. The test that ticked it checked the
document's content, not the time.
"""

from __future__ import annotations

from dev_org.core.delivery.steps.delivery.engine_report import EngineReport
from dev_org.core.delivery.steps.delivery.evidence import BranchHead, criterion_evidence_lines
from dev_org.model.board.lifecycle import CriterionEvidence, attempt_outcome

_CRITERION_1 = (
    "The local checks are read once per document and looked up per delivery. "
    "`dev-org stats --json --window 24h` on the real trace finishes in under 20 seconds, "
    "measured before and after in the PR. "
    "The document is the same as before for a fixed trace, pinned by a test."
)
_CRITERION_2 = (
    "The trace read skips a line before parsing it when its time is before the window's lead-in. "
    "A test with a recorded trace gives the same events as the full parse."
)
_CRITERION_3 = (
    "When the command still times out, the Stats tab says it timed out and after how long, "
    'not "could not be read".'
)
_ISSUE_2425 = f"""## Why

The Stats tab shows no charts.

## Acceptance criteria

- [ ] 1. {_CRITERION_1}
- [ ] 2. {_CRITERION_2}
- [ ] 3. {_CRITERION_3}
"""
_FILE = "src/dev_org/entries/tui/tests/test_stats_checks.py::"
_TESTS = {
    "1": _FILE + "test_the_document_for_a_fixed_trace_keeps_its_stage_minutes",
    "2": _FILE + "test_skipping_lines_before_the_lead_in_gives_the_same_events",
    "3": _FILE + "test_a_timed_out_stats_command_says_so_and_after_how_long",
}
_PUSH_ON_2427 = (
    (
        "The first criterion is not met: on the real trace the command takes 42 seconds of wall time "
        "against a target of under 20."
    ),
    "Only 15 of those 42 seconds are the computer's own work; the rest is waiting on GitHub.",
)
_MEASURED = "test_stats_on_the_real_trace_finishes_under_20_seconds"


def _no_git(*_args: str) -> str:
    return ""


def _evidence(report: EngineReport, tests: dict[str, str]) -> tuple[CriterionEvidence, ...]:
    return criterion_evidence_lines(
        {"body": _ISSUE_2425},
        report=report,
        verification={"results": [{"passed": True}]},
        junit={name.rsplit("::", 1)[-1]: "passed" for name in tests.values()},
        head=BranchHead(git=_no_git, name="devorg/2425", test_changed=lambda _test: True),
    )


def _lines(report: EngineReport, tests: dict[str, str]) -> tuple[str, ...]:
    return tuple(item.evidence for item in _evidence(report, tests))


def test_the_text_of_pr_2427_leaves_criterion_1_unticked_and_the_pr_a_draft() -> None:
    """AC1: the engine's "first criterion is not met" keeps criterion 1 unticked and names it."""
    evidence = _evidence(EngineReport(weak_points=_PUSH_ON_2427, criteria=_TESTS), _TESTS)
    first, second, third = evidence
    assert not first.ticked
    assert first.evidence == "Not met: the engine's report says criterion 1 is not met."
    assert second.ticked
    assert third.ticked
    assert attempt_outcome(evidence=evidence).draft


def test_a_criterion_the_engine_names_by_number_as_unmet_stays_unticked() -> None:
    """AC1: "criterion 3 is not met" in the intent overrules a passing test."""
    intent = ("Criterion 3 is not met yet; the tab was not run by hand.",)
    lines = _lines(EngineReport(intent=intent, criteria=_TESTS), _TESTS)
    assert lines[2].startswith("Not met:")
    assert "criterion 3" in lines[2]
    assert lines[1].startswith("Checked:")


def test_a_time_limit_without_a_measured_value_is_not_ticked() -> None:
    """AC2: a passing test that never names the time does not tick "under 20 seconds"."""
    lines = _lines(EngineReport(criteria=_TESTS), _TESTS)
    assert lines[0].startswith("Not met:")
    assert 'no evidence names the measured value for "under 20 seconds"' in lines[0]
    assert lines[2].startswith("Checked:")


def test_a_time_limit_with_a_measured_value_is_ticked() -> None:
    """AC2: a test whose name carries the measured time ticks the limit."""
    measured = {**_TESTS, "1": f"tests/test_stats_speed.py::{_MEASURED}"}
    lines = _lines(EngineReport(criteria=measured), measured)
    assert lines[0] == f"Checked: `{_MEASURED}` passed."
