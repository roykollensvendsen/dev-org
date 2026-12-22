"""Which failed check a pull request's newest commit gives, and when it gives none (issue #2986)."""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING

import pytest

from dev_org.agents.quality_python import complexity
from dev_org.core import junit_results, red_runs
from dev_org.core.red_runs import RedRun, red_run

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


@pytest.mark.parametrize(("module", "reader"), [(red_runs, "red_run"), (junit_results, "failed_cases")])
def test_no_function_that_finds_a_failure_is_over_complexity_ten(module: ModuleType, reader: str) -> None:
    """Both files are measured the way the quality report measures them."""
    tree = ast.parse(pathlib.Path(str(module.__file__)).read_text(encoding="utf-8"))
    found = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert reader in found
    assert {name: score for name, score in found.items() if score > 10} == {}
