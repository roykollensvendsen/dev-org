"""Which failed check a pull request's newest commit gives, and when it gives none (issue #2986)."""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.adapters.gateway.github.ci import GitHubCiMixin
from dev_org.adapters.gateway.github_ci_handback import red_run_source
from dev_org.core.merge.ci.ci_handback import FAILED_AGAIN_EVENT, CiHandback
from dev_org.model.board.board import BoardIssue
from dev_org.model.results import junit_results, red_runs
from dev_org.model.results.job_log import failing_tests
from dev_org.model.results.red_runs import RedRun, red_run

if TYPE_CHECKING:
    from types import ModuleType

HEAD = "a" * 40
OLDER = "b" * 40


@pytest.mark.parametrize(
    ("head_sha", "job_sha", "in_progress"),
    [
        pytest.param(HEAD, HEAD, True, id="run in progress"),
        pytest.param("", "", False, id="missing commit"),
        pytest.param(HEAD, OLDER, False, id="failure on an older commit"),
        pytest.param(HEAD, None, False, id="job without a commit"),
    ],
)
def test_no_failed_check_is_given(head_sha: str, job_sha: str | None, *, in_progress: bool) -> None:
    """A run that may still turn green, or a failure not on the newest commit, is no red run."""
    jobs = [{"name": "test", "head_sha": job_sha}]
    assert red_run(pr="7", head_sha=head_sha, jobs=jobs, in_progress=in_progress) is None


@pytest.mark.parametrize("empty", [{}, dict.fromkeys(("name", "run_id", "job_id", "log", "run_attempt"))])
def test_missing_job_fields_become_empty_text(empty: dict[str, object]) -> None:
    """A field the job lacks, or holds as None, reads as empty text and never as the word None."""
    found = red_run(pr="7", head_sha=HEAD, jobs=[{"head_sha": HEAD, **empty}], in_progress=False)
    assert found == RedRun(pr="7", check="", run_id="", head_sha=HEAD, log="", attempt="")


def test_the_first_failure_on_the_newest_commit_is_given_with_its_fields() -> None:
    """An older commit's failure is passed over, and numbers in the job become text."""
    jobs: list[dict[str, object]] = [
        {"head_sha": OLDER, "name": "old"},
        {"head_sha": HEAD, "name": "lint", "run_id": 12, "job_id": 34, "log": "E501", "run_attempt": 2},
        {"head_sha": HEAD, "name": "later"},
    ]
    found = red_run(pr="7", head_sha=HEAD, jobs=jobs, in_progress=False)
    assert found == RedRun(pr="7", check="lint", run_id="12", head_sha=HEAD, log="E501", attempt="2")


def test_the_job_id_stands_in_for_a_missing_run_id() -> None:
    """A job that names no run is still told apart by its own id."""
    found = red_run(pr="7", head_sha=HEAD, jobs=[{"head_sha": HEAD, "job_id": 34}], in_progress=False)
    assert found is not None
    assert found.run_id == "34"


_GATE_LOG = "Error: one of the test groups failed\nError: Process completed with exit code 1.\n"
_GROUP_LOG = (
    "2026-12-25T06:00:00.0Z tests/test_x.py F\n"
    "2026-12-25T06:00:01.0Z FAILED tests/test_x.py::test_y - AssertionError\n"
)


class _RecordedRun(GitHubCiMixin):
    """GitHub answers recorded from a run like PR #3952's: the gate listed first, then its test group."""

    repo = "o/r"

    def __init__(self, required: frozenset[str]) -> None:
        self.required = required

    def _required_check_names(self) -> frozenset[str]:
        return self.required

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": 3952, "branch": "devorg/3800-a-slice", "head_sha": HEAD}]

    def add_issue_label(self, external_id: str, label: str) -> None:
        raise AssertionError((external_id, label))

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        del method, body
        if path == "/repos/o/r/pulls/3952":
            return {"head": {"sha": HEAD}}
        if "/check-runs" in path:
            return {
                "check_runs": [
                    {"id": 2, "name": "checks (3.14)", "status": "completed", "conclusion": "failure"},
                    {"id": 1, "name": "checks (3.14, 1)", "status": "completed", "conclusion": "failure"},
                    {"id": 3, "name": "commits", "status": "completed", "conclusion": "success"},
                ]
            }
        ident = int(path.rsplit("/", 1)[1])
        return {"id": ident, "run_id": 900, "run_attempt": 2, "steps": []}

    def _raw(self, method: str, path: str) -> str:
        del method
        return _GROUP_LOG if path == "/repos/o/r/actions/jobs/1/logs" else _GATE_LOG


@pytest.mark.parametrize(
    "required",
    [
        pytest.param(frozenset(), id="branch protection unreadable"),
        pytest.param(frozenset({"checks (3.14)", "commits"}), id="branch protection read"),
    ],
)
def test_a_red_gate_names_the_test_its_failed_group_names(required: frozenset[str]) -> None:
    """The gate's log only says a group failed; the group's ``FAILED`` line names the test (issue #4103)."""
    github = _RecordedRun(required)
    red = red_run(pr="3952", head_sha=HEAD, jobs=github.failed_check_jobs(pr="3952"), in_progress=False)
    assert red is not None
    assert red.check == "checks (3.14)"
    assert failing_tests(red.log) == ("tests/test_x.py::test_y",)


def test_a_failed_again_event_carries_the_named_test() -> None:
    """The loop's red-CI step traces ``ci.failed_again`` with the test the group names (issue #4103)."""
    github = _RecordedRun(frozenset())
    events: list[tuple[str, dict[str, object]]] = []
    step = CiHandback(
        source=red_run_source(lambda: github),
        give_up=lambda _red: None,
        rerun=lambda _red: None,
        emit=lambda event, payload: events.append((event, payload)),
    )
    step(BoardIssue(external_id="GH-3800", title="", has_open_pr=True))
    failed_again = [payload for event, payload in events if event == FAILED_AGAIN_EVENT]
    assert [payload["tests"] for payload in failed_again] == [["tests/test_x.py::test_y"]]


@pytest.mark.parametrize(("module", "reader"), [(red_runs, "red_run"), (junit_results, "failed_cases")])
def test_no_function_that_finds_a_failure_is_over_complexity_ten(module: ModuleType, reader: str) -> None:
    """Both files are measured the way the quality report measures them."""
    tree = ast.parse(pathlib.Path(str(module.__file__)).read_text(encoding="utf-8"))
    found = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert reader in found
    assert {name: score for name, score in found.items() if score > 10} == {}
