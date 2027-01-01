"""A delivery failing only the tests main fails too is kept, and waits for main (issue #4491)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery.checks import checks_handback
from dev_org.core.delivery.checks.checks_handback import Room
from dev_org.core.delivery.steps.delivery.attempt import _a_check_failed
from dev_org.core.delivery.steps.delivery.checks import ChecksMixin
from dev_org.core.delivery.steps.delivery.pr_body import _checked_text
from dev_org.core.merge.ci.ci_handback import MAIN_FAILURE_EVENT, CiHandback
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.lifecycle import attempt_outcome
from dev_org.model.results import red_runs
from dev_org.model.results.junit_results import JUNIT_FAILED
from dev_org.model.results.red_runs import RedRun

if TYPE_CHECKING:
    from collections.abc import Sequence

MAINS = "tests/test_a.py::test_main_broke"
OURS = "tests/test_b.py::test_this_change_broke"


class _Board:
    """A board adapter whose main run failed the given tests."""

    def __init__(self, failed: Sequence[str]) -> None:
        self.failed = failed

    def main_failed_logs(self) -> list[str]:
        return [f"FAILED {test} - AssertionError" for test in self.failed]


class _Gateway:
    def __init__(self, failed: Sequence[str]) -> None:
        self.board = _Board(failed)


class _Checks(ChecksMixin):
    def __init__(self, main_failed: Sequence[str]) -> None:
        self.gateway = _Gateway(main_failed)

    def mark(self, verification: dict[str, object]) -> dict[str, object]:
        """The checks' result as ``_verify`` returns it, marked when main fails its tests."""
        return self._with_main_red(verification)


def _red(*tests: str) -> dict[str, object]:
    """A checks' result whose one gate failed the given tests."""
    return {
        "results": [{"command": "dev-org check", "passed": False, "tail": ["1 failed"]}],
        "ran_any": True,
        JUNIT_FAILED: [{"name": test} for test in tests],
    }


def _never_turn(prompt: str, left: int) -> object:
    message = f"handed back: {prompt} ({left}s)"
    raise AssertionError(message)


def test_a_delivery_failing_only_mains_test_is_not_handed_back_and_waits_for_main() -> None:
    verification = _Checks([MAINS]).mark(_red(MAINS))

    assert verification[red_runs.MAIN_RED] == [MAINS]
    assert not _a_check_failed(verification)
    kept = checks_handback.hand_back_red_checks(
        verification, budget=Room(3600, 10.0, 10.0), engine_turn=_never_turn, republish=(), reverify=dict
    )
    assert kept is verification
    assert "Waits for main" in _checked_text(verification, "abc123")


def test_a_failure_in_any_other_test_still_counts_as_the_deliverys_own() -> None:
    checks = _Checks([MAINS])

    verification = checks.mark(_red(MAINS, OURS))

    assert red_runs.MAIN_RED not in verification
    assert _a_check_failed(verification)
    assert checks_handback.failed_gates(verification)
    assert red_runs.known_red([OURS], [MAINS]) == ()


def test_a_green_main_leaves_a_red_delivery_its_own() -> None:
    verification = _Checks([]).mark(_red(MAINS))

    assert red_runs.MAIN_RED not in verification
    assert _a_check_failed(verification)


class _UnreadBoard:
    """A board adapter whose read of main's run fails."""

    def main_failed_logs(self) -> list[str]:
        message = "GitHub did not answer"
        raise RuntimeError(message)


def test_an_unread_main_leaves_a_red_delivery_its_own() -> None:
    checks = _Checks([])
    checks.gateway.board = _UnreadBoard()

    verification = checks.mark(_red(MAINS))

    assert red_runs.MAIN_RED not in verification
    assert _a_check_failed(verification)


def test_a_red_main_and_a_pull_request_failing_only_mains_test_keeps_the_pull_request() -> None:
    verification = _Checks([MAINS, OURS]).mark(_red(MAINS))

    outcome = attempt_outcome(evidence=(), partial_reason="", checks_failed=_a_check_failed(verification))

    assert not outcome.draft
    assert not outcome.checks_failed
    assert checks_handback.red_check_decision(verification, Room(3600, 10.0, 10.0)) is None
    assert red_runs.waits_for_main_lines(verification)


def _ci_turn(failed: Sequence[str], on_main: Sequence[str]) -> tuple[object, list[str]]:
    """One look of the loop's red-CI step at a pull request whose run failed ``failed``."""
    log = "\n".join(f"FAILED {test} - AssertionError" for test in failed)
    red = RedRun(pr="7", check="tests", run_id="1", head_sha="abc", log=log)
    events: list[str] = []
    step = CiHandback(
        source=lambda _issue: red,
        give_up=lambda _red: None,
        main_failures=lambda: list(on_main),
        emit=lambda event, _payload: events.append(event),
    )
    sent = step(BoardIssue(external_id="GH-7", title="", has_open_pr=True))
    return sent, events


def test_a_pull_requests_ci_failing_only_mains_test_is_kept_and_any_other_is_handed_back() -> None:
    kept, kept_events = _ci_turn([MAINS, MAINS], [MAINS])
    own, own_events = _ci_turn([MAINS, OURS], [MAINS])

    assert kept is None
    assert MAIN_FAILURE_EVENT in kept_events
    assert own is not None
    assert MAIN_FAILURE_EVENT not in own_events
