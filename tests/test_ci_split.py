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


def test_the_group_job_runs_every_group_of_a_fixed_split() -> None:
    """The matrix names a contiguous group count that the check actually uses."""
    job = _job("checks")
    groups = [int(n) for n in re.findall(r"group: \[([\d,\s]+)\]", job)[0].split(",")]
    assert groups == list(range(1, len(groups) + 1)), groups
    # The same count must reach the check a job runs, so a group cannot be
    # added to the matrix without the split count following it.
    count = len(groups)
    assert f"DEVORG_TEST_SPLITS: {count}" in job
    assert "DEVORG_TEST_GROUP: ${{ matrix.group }}" in job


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


def test_one_aggregate_job_carries_the_check_name_branch_protection_waits_on() -> None:
    """The `checks (3.14)` name is produced once, by the aggregate job."""
    aggregate = _job("checks-final")
    assert "name: checks (3.14)" in aggregate


def test_the_aggregate_depends_on_the_whole_group_job() -> None:
    """The gate waits on every group, so no group can silently stay missing."""
    aggregate = _job("checks-final")
    assert re.search(r"^    needs: \[changes, checks\]$", aggregate, re.MULTILINE)


def test_the_aggregate_yields_to_no_group_except_a_clean_or_docs_skip() -> None:
    """A failed or cancelled group turns the aggregate red, never green.

    GitHub collapses the whole group matrix into one result, so a single failed
    or cancelled group is enough to fail the aggregate's explicit check. The
    only result the gate tolerates besides a full success is a whole-run skip,
    which is the docs-only path where the group jobs are rightly skipped.
    """
    aggregate = _job("checks-final")
    assert re.search(
        r"needs\.checks\.result == 'failure' \|\| needs\.checks\.result == 'cancelled'", aggregate
    )
    assert "if: always()" in aggregate
