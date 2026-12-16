"""The CI workflow runs the database evidence and the project's own check.

The durable-store tests are only evidence when CI actually runs them against
a real server. These tests read the workflow so a later edit cannot quietly
drop the PostgreSQL service, let the tests skip, or remove the command a
delivery runner uses to verify its work.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parent.parent


def _checks_job() -> str:
    """The ``checks`` job's YAML block, from its name to the next job."""
    text = (ROOT / ".github/workflows/checks.yml").read_text()
    match = re.search(r"^  checks:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)", text, re.MULTILINE | re.DOTALL)
    assert match, "no `checks` job in .github/workflows/checks.yml"
    return match.group(1)


def test_the_checks_job_provides_a_postgresql_16_service() -> None:
    """The database tests have a real server, not a skip.

    The image is the official postgres:16, pulled either from Docker Hub
    or through Google's mirror of it (Docker Hub rate-limited the runners
    on 16 December 2026).
    """
    assert re.search(r"^\s+image: (mirror\.gcr\.io/library/)?postgres:16$", _checks_job(), re.MULTILINE)


def test_the_checks_job_installs_from_the_committed_lock() -> None:
    """The environment is reproducible and still includes the dev tools."""
    job = _checks_job()
    assert "uv sync --locked" in job
    assert "--all-extras" in job


def test_the_checks_job_runs_the_project_check() -> None:
    """CI proves the same command a delivery runner invokes stays green."""
    assert re.search(r"^\s+run: uv run dev-org check$", _checks_job(), re.MULTILINE)


def test_the_backup_tests_get_the_service_container() -> None:
    """The backup evidence runs instead of skipping for want of a container."""
    assert "DEVORG_PG_CONTAINER" in _checks_job()


def test_the_suite_runs_shuffled_with_a_replayable_seed() -> None:
    """The whole suite runs randomly and prints the seed for a replay.

    A test that passes only because an earlier one left state behind fails here,
    and the exact run is replayable as ``pytest --randomly-seed=N`` (t-GH-836).
    The CI step runs pytest with ``-q``, whose report header would hide the
    seed, so the suite's own conftest prints the seed and this test keeps both
    the workflow's shuffle flags and that hook present.
    """
    job = _checks_job()
    assert "-p randomly" in job
    assert "-n auto" in job
    assert "PYTEST_ADDOPTS" in job
    conftest = (ROOT / "tests/conftest.py").read_text()
    assert "def pytest_sessionstart(" in conftest
    assert "randomly-seed" in conftest


def test_the_deferred_list_no_longer_waits_for_the_lockfile() -> None:
    """The lockfile is committed and used, so that deferred row is done."""
    deferred = (ROOT / "decisions/deferred.md").read_text()
    assert "Commit `uv.lock`" not in deferred
