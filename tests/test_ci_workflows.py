"""The required PR checks stay fast; slow tests run nightly (issue #265).

The workflow files are the contract: lint, types, unit, and PostgreSQL must
be separate parallel jobs, the live-marked tests must run on a schedule on
``main``, and a red nightly run must open an issue naming the failing test.
These tests read the workflows so a later edit cannot quietly merge the
lanes again or drop the nightly safety net.
"""

from __future__ import annotations

import re
import runpy
from pathlib import Path

ROOT = Path(__file__).parent.parent
CHECKS = ROOT / ".github/workflows/checks.yml"
NIGHTLY = ROOT / ".github/workflows/nightly.yml"


def _job(text: str, name: str) -> str:
    """One job's YAML block, from its ``name:`` to the next job."""
    match = re.search(
        rf"^  {re.escape(name)}:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)", text, re.MULTILINE | re.DOTALL
    )
    assert match, f"no `{name}` job in the workflow"
    return match.group(1)


def test_required_checks_are_parallel_jobs() -> None:
    """Lint, types, unit, and PostgreSQL are separate jobs, not one chain."""
    text = CHECKS.read_text()
    for name in ("lint", "types", "unit", "postgres"):
        block = _job(text, name)
        assert "needs:" not in block, f"{name} waits on another job; the gates must run in parallel"

    assert "uv run ruff check . && uv run ruff format --check ." in _job(text, "lint")
    assert "uv run mypy src" in _job(text, "types")
    unit = _job(text, "unit")
    assert '-m "not db and not live"' in unit
    assert "--cov" in unit


def test_the_postgresql_job_runs_the_database_tests_against_a_real_server() -> None:
    """The database lane has a postgres:16 service and fails instead of skipping."""
    block = _job(CHECKS.read_text(), "postgres")

    assert "image: postgres:16" in block
    assert "DEVORG_PG_DSN:" in block
    assert "-m db" in block
    # The backup tests need the server's own version-matched pg_dump.
    assert "DEVORG_PG_CONTAINER" in block


def test_the_protected_checks_context_fans_in_every_gate() -> None:
    """`checks (3.14)` stays the required context and means all gates passed."""
    block = _job(CHECKS.read_text(), "checks")

    assert "needs: [lint, types, unit, postgres]" in block
    assert "if: always()" in block
    assert 'python: ["3.14"]' in block


def test_live_tests_run_nightly_on_main() -> None:
    text = NIGHTLY.read_text()

    assert "schedule:" in text
    assert 'cron: "0 2 * * *"' in text
    assert "ref: main" in text
    assert "-m live" in text
    assert "issues: write" in text
    assert "scripts/nightly_issue.py" in text
    assert "steps.live.outcome == 'failure'" in text


def test_the_nightly_issue_names_the_failing_test(tmp_path) -> None:
    """The red-nightly issue is built from the JUnit report's failed cases."""
    script = runpy.run_path(str(ROOT / "scripts/nightly_issue.py"))
    junit = tmp_path / "nightly.xml"
    junit.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<testsuite>
  <testcase classname="tests.test_live_pilot" name="test_a_real_issue" />
  <testcase classname="tests.test_runtime_podman" name="test_live_create_inspect_end">
    <failure message="boom" />
  </testcase>
  <testcase classname="tests.test_live_trial" name="test_a_paid_trial">
    <error message="boom" />
  </testcase>
</testsuite>
"""
    )

    tests = script["failing_tests"](junit)
    body = script["build_body"](
        tests=tests,
        log="",
        run_url="https://github.com/roykollensvendsen/dev-org/actions/runs/1",
        sha="abc123",
    )

    assert tests == [
        "tests.test_runtime_podman::test_live_create_inspect_end",
        "tests.test_live_trial::test_a_paid_trial",
    ]
    assert "test_live_create_inspect_end" in body
    assert "test_a_paid_trial" in body
    assert script["MARKER"] in body
    assert "https://github.com/roykollensvendsen/dev-org/actions/runs/1" in body


def test_a_missing_junit_report_still_produces_an_actionable_issue(tmp_path) -> None:
    """A collection error has no test cases; the issue points at the run log."""
    script = runpy.run_path(str(ROOT / "scripts/nightly_issue.py"))

    assert script["failing_tests"](tmp_path / "absent.xml") == []
    body = script["build_body"](tests=[], log="collection error", run_url="run", sha="")

    assert "No test-level failure was parsed" in body
    assert "collection error" in body
