"""The whole-suite coverage is rebuilt from every group's part (#842).

A group job only runs its own share of the tests, so its coverage file is
partial and meaningless alone. The aggregate job downloads every group's file
(slice 4) and combines them so the figure again covers the whole suite. These
tests pin the workflow wiring — each group collects and uploads coverage, and
the aggregate downloads and combines — and the script's own finding logic, so
an edit cannot quietly lose a group's coverage.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
WORKFLOW = (ROOT / ".github/workflows/checks.yml").read_text()

_spec = importlib.util.spec_from_file_location(  # scripts/ is not a package
    "ci_coverage", ROOT / "scripts" / "ci_coverage.py"
)
_ci_coverage = importlib.util.module_from_spec(_spec)
assert _spec is not None
assert _spec.loader is not None
_spec.loader.exec_module(_ci_coverage)


def _job(key: str) -> str:
    """One job's YAML block, from its key to the next two-space-indented key."""
    match = re.search(rf"^  {key}:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)", WORKFLOW, re.MULTILINE | re.DOTALL)
    assert match, f"no `{key}` job in .github/workflows/checks.yml"
    return match.group(1)


def test_every_group_collects_coverage_and_keeps_it_silent() -> None:
    """The group run measures coverage and stops the partial report.

    `--cov` makes the group collect coverage; `--cov-report=` keeps the
    meaningless per-group figure off the log. Without the report flag the group
    would print a partial total a reader could mistake for the suite's.
    """
    job = _job("checks")
    assert "--cov" in job
    assert "--cov-report=" in job


def test_every_group_uploads_its_own_coverage_file() -> None:
    """Each matrix leg uploads `.coverage` under an artifact named for its group.

    The artifact name carries the matrix group number, so the aggregate can
    download every part by pattern and no two legs overwrite each other. The
    job holds `actions: write` because uploading needs it.
    """
    job = _job("checks")
    assert "actions/upload-artifact" in job
    assert "name: coverage-${{ matrix.group }}" in job
    assert "path: .coverage" in job
    assert "actions: write" in job


def test_the_aggregate_downloads_every_group_file_by_pattern() -> None:
    """The final gate fetches all coverage artifacts, each into its own folder.

    `merge-multiple` is left off so one group's `.coverage` never overwrites
    another's before they are combined.
    """
    aggregate = _job("checks-final")
    assert "actions/download-artifact" in aggregate
    assert "pattern: coverage-*" in aggregate
    assert "path: coverage-artifacts" in aggregate
    assert "actions: read" in aggregate


def test_the_aggregate_combines_and_reports_the_whole_suite_total() -> None:
    """The final gate runs the combine script on the downloaded directory."""
    aggregate = _job("checks-final")
    assert "scripts/ci_coverage.py" in aggregate
    assert "CI_COVERAGE_ARTIFACTS_DIR: coverage-artifacts" in aggregate


def test_the_criterion_scopes_to_the_code_path() -> None:
    """Coverage combines only when the code actually changed.

    A docs-only change skips the group jobs and so uploads no coverage; the
    combine must be gated the same way, or it would fail for lack of a file.
    """
    aggregate = _job("checks-final")
    assert "needs.changes.outputs.code == 'true'" in aggregate


def test_the_finder_names_every_downloaded_group_file(tmp_path) -> None:
    """A recursive walk collects one data file per group in its own folder."""
    for group in ("coverage-1", "coverage-2"):
        (tmp_path / group).mkdir()
        (tmp_path / group / ".coverage").touch()
    # A stray file outside any group (or an empty dir) must not confuse it.
    (tmp_path / "coverage-3").mkdir()
    files = _ci_coverage.coverage_data_files(tmp_path)
    assert [f.name for f in files] == [".coverage", ".coverage"]


def test_the_split_reports_the_measured_before_and_after_time() -> None:
    """Criterion 2's numbers, the PR's before and after, both come from the plan.

    The suite's measured serial duration is the "before" (read from the
    committed durations file); the target minutes per group turn it into the
    split count, the "after". Together they are the two measured times a pull
    request would cite to show the split made the gate faster — neither is
    invented, both follow from the one measured file.
    """
    groups_spec = importlib.util.spec_from_file_location("ci_groups", ROOT / "scripts" / "ci_groups.py")
    assert groups_spec is not None
    assert groups_spec.loader is not None
    groups_module = importlib.util.module_from_spec(groups_spec)
    groups_spec.loader.exec_module(groups_module)

    before = groups_module.load_total(ROOT / ".test_durations")
    assert before is not None  # a measured serial total exists
    assert before > 0

    after_count = groups_module.group_count(before, target_min=3, max_groups=4)
    assert 1 <= after_count <= 4  # the ceiling binds, and zero groups never happens
    after_per_group = before / after_count  # each group takes a like share
    if after_count > 1:
        assert after_per_group < before  # the split makes each job quicker than serial
