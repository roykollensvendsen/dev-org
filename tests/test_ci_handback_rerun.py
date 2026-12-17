"""A red CI run is rerun once, and a failure main shares is not handed back (issue #1383)."""

from __future__ import annotations

import contextlib

from dev_org.core.board import BoardIssue
from dev_org.core.ci_handback import (
    CI_EVENT,
    FAILED_AGAIN_EVENT,
    RERUN_EVENT,
    CiHandback,
    RedRun,
    failing_tests,
)

HEAD = "abc123def4567890"
LOG = "collected 9 items\n\x1b[31mFAILED tests/test_x.py::test_y - AssertionError\x1b[0m\n"

Events = list[tuple[str, dict[str, object]]]


def _issue() -> BoardIssue:
    return BoardIssue(
        external_id="1366",
        title="a delivery",
        labels=frozenset({"ready"}),
        has_open_pr=True,
        body="## Why\n\nNeeded.\n",
    )


class Pr:
    """One pull request's red run as the source reports it, attempt by attempt."""

    def __init__(self) -> None:
        self.attempt = 1
        self.red = True
        self.reruns: list[str] = []

    def source(self, _issue: BoardIssue) -> RedRun | None:
        if not self.red:
            return None
        return RedRun(
            pr="1366", check="tests", run_id="77", head_sha=HEAD, log=LOG, attempt=str(self.attempt)
        )

    def rerun(self, red: RedRun) -> None:
        self.reruns.append(red.run_id)
        self.attempt += 1


def _step(pr: Pr, events: Events) -> CiHandback:
    return CiHandback(
        source=pr.source,
        give_up=lambda _red: None,
        rerun=pr.rerun,
        emit=lambda kind, payload: events.append((kind, payload)),
    )


def test_a_red_run_is_rerun_first_and_handed_back_only_when_it_fails_again() -> None:
    pr = Pr()
    events: Events = []
    step = _step(pr, events)
    assert step(_issue()) is None
    assert pr.reruns == ["77"]
    sent = step(_issue())
    assert sent is not None
    assert sent.event == CI_EVENT
    assert pr.reruns == ["77"]
    assert [kind for kind, _ in events] == [RERUN_EVENT, FAILED_AGAIN_EVENT]
    assert all(payload["tests"] == ["tests/test_x.py::test_y"] for _, payload in events)


def test_a_rerun_that_passes_is_not_handed_back() -> None:
    pr = Pr()
    events: Events = []
    step = _step(pr, events)
    assert step(_issue()) is None
    pr.red = False
    assert step(_issue()) is None
    assert [kind for kind, _ in events] == [RERUN_EVENT]
    assert step.turns == {}


def test_a_refused_rerun_leaves_the_red_run_to_be_asked_again() -> None:
    pr = Pr()
    calls: list[int] = []

    def refused(_red: RedRun) -> None:
        calls.append(1)
        if len(calls) == 1:
            raise OSError

    step = CiHandback(source=pr.source, give_up=lambda _red: None, rerun=refused)
    with contextlib.suppress(OSError):
        step(_issue())
    assert step(_issue()) is None
    assert len(calls) == 2


def test_failing_tests_are_read_from_the_log_each_once() -> None:
    log = LOG + "ERROR tests/test_z.py::test_w\nFAILED tests/test_x.py::test_y\nFAILED to start\n"
    assert failing_tests(log) == ("tests/test_x.py::test_y", "tests/test_z.py::test_w")
