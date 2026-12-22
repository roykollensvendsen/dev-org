"""The CI suite is split into groups and gated by one aggregate check (#839).

The workflow's group jobs must together cover the whole suite, and one
aggregate job must carry the check name branch protection already waits on and
must go red whenever any group failed or was cancelled — the properties that
keep a missing group from ever counting as a green gate. These tests hold the
wiring to that contract so an edit cannot quietly uncouple them.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
WORKFLOW = (ROOT / ".github/workflows/checks.yml").read_text()


def _job(key: str) -> str:
    """One job's YAML block, from its key to the next two-space-indented key."""
    match = re.search(rf"^  {key}:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)", WORKFLOW, re.MULTILINE | re.DOTALL)
    assert match, f"no `{key}` job in .github/workflows/checks.yml"
    return match.group(1)


def test_the_matrix_group_count_comes_from_the_planning_job() -> None:
    """The matrix takes its group count from the planning job, never a list.

    The suite's measured size decides how many groups run. The planning job
    hands the matrix to the group job with fromJSON, and the same count reaches
    the split the check runs, so a group always lies within the splits.
    """
    job = _job("checks")
    assert "group: ${{ fromJSON(needs.groups.outputs.matrix) }}" in job
    assert "DEVORG_TEST_GROUP: ${{ matrix.group }}" in job
    assert "DEVORG_TEST_SPLITS: ${{ needs.groups.outputs.count }}" in job
    assert "group: [1, 2, 3, 4]" not in job


def test_the_planning_job_reads_durations_and_names_each_setting() -> None:
    """A dedicated job runs the counter and exposes both named controls.

    The target time and the ceiling are the two named settings, so whoever
    tunes CI changes one line each. The job must run the counter script; the
    script's own arithmetic and its one-group fallback are pinned elsewhere.
    """
    planner = _job("groups")
    assert "python scripts/ci_groups.py" in planner
    assert "CI_TARGET_PER_GROUP_MIN" in planner
    assert "CI_MAX_GROUPS" in planner
    assert "outputs:" in planner
    assert "count: ${{ steps.plan.outputs.count }}" in planner
    assert "matrix: ${{ steps.plan.outputs.matrix }}" in planner
    # The planner is gated like the group jobs, so a docs-only change skips it.
    assert "needs.changes.outputs.code" in planner


def test_the_split_reads_a_committed_durations_file() -> None:
    """The balance the split needs comes from a measured, committed file.

    The group jobs run `dev-org check` with pytest-split enabled; the split
    would still work without the durations file (pytest-split assumes an
    average for an unknown test), but the balance that makes the groups equal
    comes from the measured file. Keeping it in the repository and the plugin
    in the dev tooling is what this test pins.
    """
    assert (ROOT / ".test_durations").is_file()
    pyproject = (ROOT / "pyproject.toml").read_text()
    assert "pytest-split" in pyproject


def test_the_guide_says_how_to_refresh_the_durations_file() -> None:
    """A contributor must be able to re-measure when the suite's shape shifts."""
    guide = (ROOT / "CONTRIBUTING.md").read_text()
    assert ".test_durations" in guide
    assert "--store-durations" in guide


def test_each_group_makes_dev_org_check_run_only_its_share() -> None:
    """The delivered check command runs, limited to the named group."""
    job = _job("checks")
    assert re.search(r"^\s+run: uv run dev-org check$", job, re.MULTILINE)
    assert "DEVORG_TEST_SPLITS" in job
    assert "PYTEST_ADDOPTS" in job


def test_each_group_runs_in_parallel_and_no_group_cancels_the_others() -> None:
    """The avoid hiding a failure; a failing group must not stop the rest.

    The groups fan out over xdist workers and shuffle the suite, and the strategy
    never fails fast, so one broken group cannot cancel or hide another — the two
    properties that keep a multi-group run from collapsing into one failure.
    """
    job = _job("checks")
    assert "fail-fast: false" in job
    assert "-n auto" in job
    assert "-p randomly" in job


def test_one_aggregate_job_carries_the_check_name_branch_protection_waits_on() -> None:
    """The `checks (3.14)` name is produced once, by the aggregate job."""
    aggregate = _job("checks-final")
    assert "name: checks (3.14)" in aggregate


def test_the_aggregate_depends_on_the_whole_group_job() -> None:
    """The gate waits on every group, so no group can silently stay missing."""
    aggregate = _job("checks-final")
    needs = r"^    needs: \[changes, groups, checks, architecture, contracts, module-tests\]$"
    assert re.search(needs, aggregate, re.MULTILINE)


def test_the_aggregate_yields_to_no_group_except_a_clean_or_docs_skip() -> None:
    """A failed or cancelled group turns the aggregate red, never green.

    GitHub collapses the whole group matrix into one result, so a single failed
    or cancelled group is enough to fail the aggregate's explicit check. The
    planner that supplies the matrix is watched the same way, so a planner
    failure cannot slip through a skipped matrix. The only result the gate
    tolerates besides a full success is a whole-run skip, which is the
    docs-only path where the group jobs are rightly skipped.
    """
    aggregate = _job("checks-final")
    assert re.search(
        r"needs\.checks\.result == 'failure' \|\| needs\.checks\.result == 'cancelled'", aggregate
    )
    assert re.search(
        r"needs\.groups\.result == 'failure' \|\| needs\.groups\.result == 'cancelled'", aggregate
    )
    assert "if: always()" in aggregate
