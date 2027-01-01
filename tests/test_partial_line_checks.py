"""The ``PARTIAL`` line says whether the local checks passed, failed or never ran (DEL-R12, issue #5943).

Each case runs the real chain: the attempt's draft facts, the one
``delivery.ended`` event, the log record built from it, and the log page
``dev-org log`` and ``dev-org follow`` print.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from dev_org.core.delivery.steps.delivery import endings
from dev_org.core.delivery.steps.delivery.attempt import AttemptMixin
from dev_org.core.delivery.steps.delivery.late_checks import SKIPPED
from dev_org.core.observe.views.views import log_view
from dev_org.model.board.lifecycle import attempt_outcome
from dev_org.model.results.junit_results import HEAD_NOT_CHECKED
from dev_org.service.journal.sinks.record_builders import RECORD_BUILDERS, FollowedEvent

AT = datetime(2026, 12, 30, 9, 0, tzinfo=UTC)
RUFF = {"command": "uv run ruff check .", "passed": True, "tail": []}
PYTEST_RED = {
    "command": "uv run pytest",
    "passed": False,
    "tail": ["FAILED tests/test_x.py::test_a - AssertionError: boom", "1 failed, 3 passed in 2s"],
}


def _ended_payload(verification: dict[str, object]) -> dict[str, object]:
    """The ``delivery.ended`` payload a draft that ran out of time writes with these checks."""
    me = SimpleNamespace(_changed_paths=lambda _branch: ["src/x.py"])
    run = SimpleNamespace(external_id="GH-5", branch="feature/5")
    verified = SimpleNamespace(verification=verification, head="abc1234")
    ending = SimpleNamespace(draft=True, outcome=attempt_outcome(partial_reason="out of time"))
    facts = vars(AttemptMixin)["_draft_facts"](me, run, None, verified, ending, "7")
    events: list[dict[str, object]] = []
    state = endings.AttemptState(1, draft_released=False, draft_kept=True, facts=facts, ledger=None)
    ending_facts = endings.Ending("ran out of time", "opened", 7, draft=True, partial=True)
    endings.emit_delivery_ended(endings.Run("GH-5", "t-GH-5", "a-1", events.append), ending_facts, state)
    payload = events[0]["payload"]
    assert isinstance(payload, dict)
    return payload


def _partial_lines(verification: dict[str, object]) -> list[str]:
    """The lines of the ``PARTIAL`` event on the log page."""
    payload = _ended_payload(verification)
    record = RECORD_BUILDERS["delivery.ended"](FollowedEvent({}, payload, 5, AT))
    assert record is not None
    page = log_view.render([record], log_view.LogView(project="roykollensvendsen/dev-org", read_at=AT))
    start = next(index for index, line in enumerate(page) if "PARTIAL" in line)
    return [line.strip() for line in page[start:]]


def test_partial_line_says_checks_passed_when_they_passed() -> None:
    """Criterion 1: every local check ran and passed."""
    lines = _partial_lines({"results": [RUFF, {**RUFF, "command": "uv run pytest"}]})
    assert "checks passed" in lines
    assert not any(line.startswith(("checks failed", "checks not run")) for line in lines)


def test_partial_line_says_checks_failed_and_names_the_check() -> None:
    """Criterion 2: the failed check is named, with the DEL-R63 words."""
    lines = _partial_lines({"results": [RUFF, PYTEST_RED]})
    failed = lines.index("checks failed: uv run pytest")
    assert lines[failed + 1] == "local checks: 1 test failed"
    assert "checks passed" not in lines


def test_partial_line_says_checks_failed_for_a_linter_once() -> None:
    """A linter's failure is named once, in DEL-R63's ``local checks: <check> failed``."""
    lines = _partial_lines({"results": [{**RUFF, "passed": False, "tail": ["E501 line too long"]}]})
    failed = lines.index("checks failed")
    assert lines[failed + 1].startswith("local checks: uv run ruff check . failed")


def test_partial_line_says_checks_not_run_when_they_never_ran() -> None:
    """Criterion 3: no check ran, a late delivery skipped them, or none ran on the head."""
    skipped = {**RUFF, "passed": True, SKIPPED: True}
    cases: list[dict[str, object]] = [
        {},
        {"results": []},
        {"results": [skipped]},
        {"results": [RUFF, skipped]},
        {"results": [RUFF], HEAD_NOT_CHECKED: True},
    ]
    for verification in cases:
        lines = _partial_lines(verification)
        assert "checks not run" in lines, verification
        assert "checks passed" not in lines, verification


def test_an_unknown_checks_word_never_reads_as_passed() -> None:
    """A word the builder does not know reads as not run (BOX-R6)."""
    payload = {"pr": 7, "pr_opened": True, "draft": True, "partial": True, "checks": "maybe"}
    record = RECORD_BUILDERS["delivery.ended"](FollowedEvent({}, payload, 5, AT))
    assert record is not None
    assert "checks not run" in record.details
