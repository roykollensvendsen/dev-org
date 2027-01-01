"""A CI run that failed only because it could not reach GitHub is rerun by itself (issue #1677)."""

from __future__ import annotations

from dev_org.core.merge.ci.ci_handback import CiHandback, RedRun
from dev_org.core.merge.ci.ci_unreachable import (
    MAX_RERUNS,
    NEEDS_YOU,
    SPACING,
    UNREACHABLE_EVENT,
    UNREACHABLE_RERUN_EVENT,
    UnreachableReruns,
    unreachable,
)
from dev_org.model.board.board import BoardIssue

HEAD = "abc123def4567890"

CHECKOUT_LOG = (
    "Run actions/checkout@v4\n"
    "Syncing repository: roykollensvendsen/dev-org\n"
    "fatal: unable to access 'https://github.com/roykollensvendsen/dev-org/': "
    "Failed to connect to github.com port 443 after 21 ms: Could not connect to server\n"
    "Error: The process '/usr/bin/git' failed with exit code 128\n"
)

TEST_LOG = (
    "Run uv run pytest\n"
    "collected 912 items\n"
    "\x1b[31mFAILED tests/test_x.py::test_y - AssertionError: Connection reset\x1b[0m\n"
    "=== 1 failed, 911 passed in 80.1s ===\n"
)


def _issue() -> BoardIssue:
    return BoardIssue(
        external_id="1675", title="a delivery", labels=frozenset({"ready"}), has_open_pr=True, body=""
    )


class Run:
    """One PR's red run, attempt by attempt, on a clock the test moves."""

    def __init__(self, log: str) -> None:
        self.log = log
        self.attempt = 1
        self.now = 0.0
        self.reruns = 0
        self.gave_up: list[str] = []
        self.asked: list[tuple[str, str]] = []
        self.events: list[str] = []

    def source(self, _issue: BoardIssue) -> RedRun:
        return RedRun(
            pr="1675", check="tests", run_id="77", head_sha=HEAD, log=self.log, attempt=str(self.attempt)
        )

    def rerun(self, _red: RedRun) -> None:
        self.reruns += 1
        self.attempt += 1

    def step(self) -> CiHandback:
        return CiHandback(
            source=self.source,
            give_up=lambda red: self.gave_up.append(red.pr),
            rerun=self.rerun,
            emit=lambda event, _payload: self.events.append(event),
            unreachable=UnreachableReruns(clock=lambda: self.now),
            stuck=lambda pr, comment: self.asked.append((pr, comment)),
        )


def test_only_the_checkout_failure_is_read_as_unreachable() -> None:
    assert unreachable(CHECKOUT_LOG)
    assert not unreachable(TEST_LOG)


def test_checkout_failure_is_rerun_without_a_turn_and_test_failure_is_not() -> None:
    checkout = Run(CHECKOUT_LOG)
    assert checkout.step()(_issue()) is None
    assert checkout.reruns == 1
    assert checkout.events == [UNREACHABLE_RERUN_EVENT]

    tests = Run(TEST_LOG)
    step = tests.step()
    step(_issue())  # the rerun-once rule of issue #1383, not the unreachable one
    assert UNREACHABLE_RERUN_EVENT not in tests.events
    sent = step(_issue())  # the second red run goes back to the engine as a turn
    assert sent is not None
    assert step.turns == {"1675": 1}


def test_rerun_at_most_three_times_five_minutes_apart_then_needs_you() -> None:
    run = Run(CHECKOUT_LOG)
    step = run.step()
    step(_issue())
    step(_issue())  # the new attempt is red again within five minutes: wait
    assert run.reruns == 1
    for _ in range(MAX_RERUNS - 1):
        run.now += SPACING
        step(_issue())
    assert run.reruns == MAX_RERUNS
    run.now += SPACING
    assert step(_issue()) is None
    assert run.reruns == MAX_RERUNS
    assert step.turns == {}
    assert run.gave_up == []
    assert run.events[-1] == UNREACHABLE_EVENT
    assert [pr for pr, _ in run.asked] == ["1675"]
    assert NEEDS_YOU in run.asked[0][1]
    step(_issue())  # asked once, not on every look
    assert len(run.asked) == 1
