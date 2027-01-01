"""A red CI run is rerun once, and a failure main shares is not handed back (issue #1383)."""

from __future__ import annotations

import contextlib
from typing import Any

from dev_org.adapters.gateway.github.ci import GitHubCiMixin
from dev_org.adapters.gateway.github_ci_handback import main_logs_on, rerun_on
from dev_org.core.merge.ci.ci_handback import (
    CI_EVENT,
    FAILED_AGAIN_EVENT,
    MAIN_FAILURE_EVENT,
    RERUN_EVENT,
    CiHandback,
    RedRun,
    main_failures_from,
)
from dev_org.core.merge.ci.ci_rerun_skip import RERUN_REFUSED_EVENT, RERUN_SKIPPED_EVENT, local_failures_on
from dev_org.model.board.board import BoardIssue
from dev_org.model.results.job_log import failed_tests_in, failing_tests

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


def test_the_core_reads_the_test_names_from_each_log_in_turn() -> None:
    other = "FAILED tests/test_z.py::test_w - boom\n"
    assert failed_tests_in([LOG, "", other]) == ["tests/test_x.py::test_y", "tests/test_z.py::test_w"]


def test_a_test_that_also_failed_on_main_is_named_main_s_failure_and_not_handed_back() -> None:
    pr = Pr()
    events: Events = []
    step = CiHandback(
        source=pr.source,
        give_up=lambda _red: None,
        rerun=pr.rerun,
        main_failures=lambda: ["tests/test_x.py::test_y"],
        emit=lambda kind, payload: events.append((kind, payload)),
    )
    assert step(_issue()) is None
    assert step(_issue()) is None
    assert pr.reruns == []
    assert step.turns == {}
    assert [kind for kind, _ in events] == [MAIN_FAILURE_EVENT]
    payload = events[0][1]
    assert payload["tests"] == ["tests/test_x.py::test_y"]
    assert "main's failure: tests/test_x.py::test_y" in str(payload["reason"])


def test_a_test_main_does_not_share_is_still_rerun() -> None:
    pr = Pr()
    events: Events = []
    step = CiHandback(
        source=pr.source,
        give_up=lambda _red: None,
        rerun=pr.rerun,
        main_failures=lambda: ["tests/test_other.py::test_z"],
        emit=lambda kind, payload: events.append((kind, payload)),
    )
    assert step(_issue()) is None
    assert [kind for kind, _ in events] == [RERUN_EVENT]


class MainOnGitHub(GitHubCiMixin):
    """The CI mixin over canned GitHub answers: main's latest run failed one job."""

    repo = "o/r"

    def __init__(self, conclusion: str = "failure") -> None:
        self.conclusion = conclusion
        self.reruns: list[str] = []

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        assert method == "GET"
        assert body is None
        if "/actions/runs?branch=main" in path:
            return {"workflow_runs": [{"id": 5, "conclusion": self.conclusion}]}
        assert path == "/repos/o/r/actions/runs/5/jobs?per_page=100"
        return {"jobs": [{"id": 8, "conclusion": "failure"}, {"id": 9, "conclusion": "success"}]}

    def _job_log(self, job_id: str) -> str:
        assert job_id == "8"
        return LOG

    def rerun_failed_jobs(self, *, run_id: str) -> None:
        self.reruns.append(run_id)


def test_main_s_failed_tests_and_the_rerun_go_through_github() -> None:
    github = MainOnGitHub()
    assert main_failures_from(main_logs_on(lambda: github))() == ["tests/test_x.py::test_y"]
    assert main_logs_on(lambda: github)() == [LOG]
    assert MainOnGitHub("success").main_failed_logs() == []
    red = RedRun(pr="1366", check="tests", run_id="77", head_sha=HEAD, log=LOG)
    rerun_on(lambda: github)(red)
    assert github.reruns == ["77"]


class ForbiddenError(OSError):
    """GitHub's answer to a rerun the app has no ``actions: write`` for: a bare 403."""

    code = 403

    def __init__(self) -> None:
        super().__init__()
        self.headers: dict[str, str] = {}

    def __str__(self) -> str:
        return "HTTP Error 403: Forbidden"


def test_a_rerun_github_refuses_for_lack_of_permission_is_handed_back_at_once() -> None:
    pr = Pr()
    events: Events = []

    def refused(_red: RedRun) -> None:
        raise ForbiddenError

    step = CiHandback(
        source=pr.source,
        give_up=lambda _red: None,
        rerun=refused,
        emit=lambda kind, payload: events.append((kind, payload)),
    )
    sent = step(_issue())
    assert sent is not None
    assert sent.event == CI_EVENT
    assert [kind for kind, _ in events] == [RERUN_REFUSED_EVENT]
    assert "403" in str(events[0][1]["reason"])


def test_a_burst_limited_rerun_still_waits_for_the_next_look() -> None:
    pr = Pr()

    def limited(_red: RedRun) -> None:
        error = ForbiddenError()
        error.headers = {"retry-after": "60"}
        raise error

    step = CiHandback(source=pr.source, give_up=lambda _red: None, rerun=limited)
    with contextlib.suppress(OSError):
        step(_issue())
    assert step.turns == {}


def test_tests_the_delivery_already_failed_locally_are_handed_back_without_a_rerun() -> None:
    pr = Pr()
    events: Events = []
    trace = [
        {
            "event_type": "delivery.ended",
            "payload": {"pr": 1366, "failing_tests": ["tests/test_x.py::test_y"]},
        },
        {"event_type": "delivery.ended", "payload": {"pr": 9, "failing_tests": []}},
    ]
    step = CiHandback(
        source=pr.source,
        give_up=lambda _red: None,
        rerun=pr.rerun,
        emit=lambda kind, payload: events.append((kind, payload)),
        local_failures=local_failures_on(lambda: trace),
    )
    sent = step(_issue())
    assert sent is not None
    assert sent.event == CI_EVENT
    assert pr.reruns == []
    assert [kind for kind, _ in events] == [RERUN_SKIPPED_EVENT]


def test_a_test_the_delivery_did_not_fail_locally_is_still_rerun() -> None:
    pr = Pr()
    trace = [
        {"event_type": "delivery.ended", "payload": {"pr": "1366", "failing_tests": ["tests/test_z.py::t"]}}
    ]
    step = CiHandback(
        source=pr.source,
        give_up=lambda _red: None,
        rerun=pr.rerun,
        local_failures=local_failures_on(lambda: trace),
    )
    assert step(_issue()) is None
    assert pr.reruns == ["77"]
