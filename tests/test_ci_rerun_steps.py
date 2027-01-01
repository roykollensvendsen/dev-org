"""Each step of deciding whether to rerun a failed CI setup (issue #2585)."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.merge.ci import ci_rerun
from dev_org.core.merge.ci.ci_rerun import rerun_setup_failure

_LIMIT = 10
_RERUN_ONCE = "PR #11 failed in setup again on the same head; not rerun twice"
_UNREADABLE = "failed jobs of PR #11 unreadable: GitHub is away"


def _job(**changes: object) -> dict[str, object]:
    """One job that failed while its container was being prepared."""
    return {
        "name": "tests (2)",
        "run_id": "77",
        "run_attempt": 1,
        "head_sha": "abc123",
        "failed_steps": ["Initialize containers"],
        **changes,
    }


class _Gateway:
    """A stand-in GitHub that answers with fixed jobs, or fails to answer."""

    def __init__(self, answer: object) -> None:
        self.answer = answer
        self.reruns: list[str] = []

    def failed_check_jobs(self, *, pr: str) -> object:
        del pr
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def rerun_failed_jobs(self, *, run_id: str) -> None:
        self.reruns.append(run_id)


class _Journal:
    """Keeps every record the rerun step writes."""

    def __init__(self) -> None:
        self.records: list[tuple[str, dict[str, object], str]] = []

    def __call__(self, kind: str, payload: dict[str, object], message: str) -> None:
        self.records.append((kind, payload, message))


@pytest.mark.parametrize(
    ("answer", "logged"),
    [
        pytest.param(RuntimeError("GitHub is away"), [_UNREADABLE], id="jobs that cannot be read"),
        pytest.param([], [], id="no failed job"),
        pytest.param([_job(), _job(failed_steps=["Run tests"])], [], id="a job that failed in a test"),
        pytest.param([_job(), _job(run_attempt=2)], [_RERUN_ONCE], id="a run already rerun"),
        pytest.param([_job(run_id="")], [], id="a job without a run number"),
    ],
)
def test_each_reason_not_to_rerun_is_kept(
    answer: object, logged: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    gateway, journal = _Gateway(answer), _Journal()

    with caplog.at_level(logging.INFO, logger="dev_org.core.merge.ci.ci_rerun"):
        asked = rerun_setup_failure(gateway, pr="11", record=journal)

    assert (asked, gateway.reruns, journal.records) == (False, [], [])
    assert caplog.messages == logged


def test_a_gateway_that_cannot_rerun_is_left_alone() -> None:
    journal = _Journal()

    assert rerun_setup_failure(object(), pr="11", record=journal) is False
    assert journal.records == []


def test_each_run_is_rerun_once_and_the_journal_names_every_check() -> None:
    gateway, journal = _Gateway([_job(run_id="78"), _job(name="lint"), _job(name="docs")]), _Journal()

    assert rerun_setup_failure(gateway, pr="11", record=journal) is True

    checks = ["docs", "lint", "tests (2)"]
    payload = {"pr": "11", "head_sha": "abc123", "checks": checks, "runs": ["77", "78"]}
    message = (
        "reran the failed jobs of PR #11 once: docs, lint, tests (2) failed in setting up "
        "the job (image pull or runner), not in a test"
    )
    assert gateway.reruns == ["77", "78"]
    assert journal.records == [("merge.ci_rerun", payload, message)]


def test_no_function_in_the_rerun_step_is_over_ten() -> None:
    path = Path(ci_rerun.__file__)
    facts = PythonAdapter().read(path.parents[3], path)
    counts = {f.name: f.complexity or 0 for f in facts.functions or ()}
    assert "rerun_setup_failure" in counts
    assert {name: count for name, count in counts.items() if count > _LIMIT} == {}
