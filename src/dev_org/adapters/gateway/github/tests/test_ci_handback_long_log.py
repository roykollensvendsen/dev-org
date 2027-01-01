"""A hand-back names its failing test even when the test's line sits outside the log's tail (issue #4195).

On 25 December PR #4178 failed its test group ``checks (3.14, 2)`` in CI run
51772332503. The loop's token could not read the branch protection, so the
group came through as required, with only the last 16 000 characters of its
log, and the ``FAILED`` line sat 18 067 characters from the end. The fixture
is the last 40 000 characters of that job's log.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dev_org.adapters.gateway.github.ci import GitHubCiMixin
from dev_org.core.merge.ci import ci_handback
from dev_org.core.merge.ci.ci_handback import UNNAMED_EVENT, CiHandback, RedRun
from dev_org.model.board.board import BoardIssue
from dev_org.model.results import job_log

_LOG = (Path(__file__).parent / "fixtures" / "ci_job_log_run_51772332503_checks_3_14_2.txt").read_text(
    encoding="utf-8"
)
_TEST = "tests/test_architecture_diagram.py::test_the_committed_layer_diagram_matches_the_code_and_is_linked"
_GATE_LOG = "##[error]a test group failed or was cancelled; this aggregate gate is red\n"
_ISSUE = BoardIssue(external_id="GH-4109", title="a delivery", has_open_pr=True)


class _Run51772332503(GitHubCiMixin):
    """PR #4178's checks as GitHub answered them, to a token that cannot read branch protection."""

    repo = "o/r"

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        del method, body
        if path == "/repos/o/r/pulls/4178":
            return {"head": {"sha": "abc"}}
        if "/check-runs" in path:
            return {
                "check_runs": [
                    {"id": 1, "name": "checks (3.14)", "conclusion": "failure"},
                    {"id": 2, "name": "checks (3.14, 2)", "conclusion": "failure"},
                ]
            }
        ident = int(path.rsplit("/", 1)[1])
        return {"id": ident, "run_id": 51772332503, "run_attempt": 2, "steps": []}

    def _required_check_names(self) -> frozenset[str]:
        return frozenset()

    def _raw(self, method: str, path: str) -> str:
        del method
        return _LOG if path.endswith("/jobs/2/logs") else _GATE_LOG


def _handback(red: RedRun | None) -> list[tuple[str, dict[str, object]]]:
    events: list[tuple[str, dict[str, object]]] = []
    step = CiHandback(
        source=lambda _issue: red,
        give_up=lambda _red: None,
        rerun=lambda _red: None,
        emit=lambda event, payload: events.append((event, payload)),
    )
    assert step(_ISSUE) is not None
    return events


def _red() -> RedRun | None:
    jobs = _Run51772332503().failed_check_jobs(pr="4178")
    return ci_handback.red_run(pr="4178", head_sha="abc", jobs=jobs, in_progress=False)


def test_the_saved_log_hides_the_failed_line_outside_the_tail() -> None:
    """The reproduction: the last 16 000 characters alone name no failed test."""
    assert job_log.failing_tests(_LOG[-16_000:]) == ()
    assert _TEST in job_log.failing_tests(_LOG)


def test_run_51772332503_hand_back_payload_names_the_diagram_test() -> None:
    """The hand-back of run 51772332503 names the diagram test, read from the job's whole log."""
    red = _red()
    assert red is not None
    payloads = [payload for _, payload in _handback(red)]
    assert all(payload["tests"] == [_TEST] for payload in payloads)
    assert _TEST in job_log.failing_tests(red.log)


def test_every_failed_job_keeps_only_the_tail_besides_its_failed_lines() -> None:
    """A job known as required is searched whole, but only its failed lines and tail are kept."""
    jobs = _Run51772332503().failed_check_jobs(pr="4178")
    group = next(job for job in jobs if job["name"] == "checks (3.14, 2)")
    log = str(group["log"])
    assert log.endswith(_LOG[-16_000:])
    assert f"FAILED {_TEST}" in log.splitlines()[0]
    assert len(log) < 16_000 + 1_000


def test_a_hand_back_whose_log_says_failed_but_names_no_test_is_recorded() -> None:
    """The flow watch's signal: a hand-back naming no test although its log has a FAILED line."""
    red = RedRun(
        pr="1", check="checks", run_id="9", head_sha="abc", log="== 1 FAILED in 3s ==\n", attempt="2"
    )
    events = _handback(red)
    unnamed = [payload for event, payload in events if event == UNNAMED_EVENT]
    assert [payload["tests"] for payload in unnamed] == [[]]


def test_a_hand_back_that_names_its_test_is_not_recorded_as_unnamed() -> None:
    """The run of 51772332503 names its test, so no unnamed hand-back is recorded."""
    assert UNNAMED_EVENT not in [event for event, _ in _handback(_red())]
