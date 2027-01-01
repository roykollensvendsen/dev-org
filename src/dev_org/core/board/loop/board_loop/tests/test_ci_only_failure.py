"""A PR that fails the same first test only on CI, three red runs in a row, is stopped (issue #6573).

On 1 January PR #6508 (issue #5412) went red on CI seven times on the same
tests while its local checks passed, and the loop handed it back each time.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from dev_org.core.merge.ci.ci_handback import CiHandback
from dev_org.model.board.board import BoardIssue
from dev_org.model.results.red_runs import RedRun
from dev_org.model.results.repeated_red import ONLY_ON_CI_EVENT, CiOnlyFailures

TEST = "tests/test_tmux.py::test_one_server_holds_the_socket"
MESSAGE = "AssertionError: two tmux servers hold /tmp/tmux-1001/default"
ISSUE = BoardIssue(external_id="5412", title="Keep one tmux server", labels=frozenset({"ready"}))


def _log(test: str = TEST) -> str:
    return f"FAILED {test} - {MESSAGE}\n= 1 failed in 2.1s ="


@dataclass
class _Rig:
    """The red-CI step with a trace, a GitHub stand-in, and the red run GitHub answers."""

    local: frozenset[str] = frozenset()
    red: RedRun | None = None
    trace: list[dict[str, object]] = field(default_factory=list)
    comments: list[tuple[str, str]] = field(default_factory=list)
    labels: list[tuple[str, str]] = field(default_factory=list)

    def step(self) -> CiHandback:
        return CiHandback(
            source=lambda _issue: self.red,
            give_up=lambda _red: None,
            rerun=lambda _red: None,
            emit=lambda event, payload: self.trace.append({"event_type": event, "payload": payload}),
            local_failures=lambda _red: self.local,
            only_on_ci=CiOnlyFailures(records=lambda: self.trace, stop=self._stop),
        )

    def _stop(self, issue: str, pr: str, comment: str) -> None:
        self.comments.append((issue, comment))
        self.labels.append((pr, "needs:human"))

    def red_runs(self, step: CiHandback, heads: list[str], test: str = TEST) -> list[object]:
        """Each head goes red, is rerun once, and goes red again; what each look answered."""
        answers: list[object] = []
        for head in heads:
            for attempt in ("1", "2"):
                self.red = RedRun(
                    pr="6508",
                    check="pytest",
                    run_id=f"run-{head}",
                    head_sha=head,
                    log=_log(test),
                    attempt=attempt,
                )
                answers.append(step(ISSUE))
        return answers


def _stops(trace: list[dict[str, object]]) -> list[dict[str, object]]:
    found: list[dict[str, object]] = []
    for record in trace:
        payload = record["payload"]
        if record["event_type"] == ONLY_ON_CI_EVENT and isinstance(payload, dict):
            found.append(payload)
    return found


def test_third_red_run_on_the_same_first_test_stops_the_hand_back_and_asks_a_human() -> None:
    rig = _Rig()
    step = rig.step()
    answers = rig.red_runs(step, ["a1", "b2"])
    assert answers[1] is not None  # the first hand-back still goes to the engine
    assert answers[3] is None  # the red run after it is stopped, never handed back
    assert rig.labels == [("6508", "needs:human")]
    assert len(rig.comments) == 1
    issue, comment = rig.comments[0]
    assert issue == "5412"
    assert "only on CI" in comment
    assert f"> {MESSAGE}" in comment
    rig.red_runs(step, ["c3"])
    assert len(rig.comments) == 1  # a stopped PR is never handed back or stopped again


def test_the_stop_is_journalled_with_the_pr_the_test_and_the_count() -> None:
    rig = _Rig()
    rig.red_runs(rig.step(), ["a1", "b2"])
    stops = _stops(rig.trace)
    assert len(stops) == 1
    assert {key: stops[0][key] for key in ("pr", "test", "count")} == {"pr": "6508", "test": TEST, "count": 4}


def test_the_count_survives_a_restart_because_it_is_read_from_the_trace() -> None:
    rig = _Rig()
    rig.red_runs(rig.step(), ["a1"])
    answers = rig.red_runs(rig.step(), ["b2"])  # a fresh step, as after a restart
    assert answers[-1] is None
    assert len(_stops(rig.trace)) == 1


def test_a_pr_whose_local_checks_failed_the_test_is_not_stopped_as_ci_only() -> None:
    rig = _Rig(local=frozenset({TEST}))
    rig.red_runs(rig.step(), ["a1", "b2"])
    assert _stops(rig.trace) == []
    assert rig.labels == []


def test_a_different_first_test_starts_the_count_again() -> None:
    rig = _Rig()
    step = rig.step()
    rig.red_runs(step, ["a1"])
    answers = rig.red_runs(step, ["b2"], test="tests/test_other.py::test_else")
    assert answers[-1] is not None
    assert _stops(rig.trace) == []
