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
from typing import TYPE_CHECKING

import coverage

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).parent.parent
WORKFLOW = (ROOT / ".github/workflows/checks.yml").read_text()

_spec = importlib.util.spec_from_file_location(  # scripts/ is not a package
    "ci_coverage", ROOT / "scripts" / "ci_coverage.py"
)
assert _spec is not None
assert _spec.loader is not None
_ci_coverage = importlib.util.module_from_spec(_spec)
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


def test_the_finder_names_every_downloaded_group_file(tmp_path: Path) -> None:
    """A recursive walk collects one data file per group in its own folder."""
    for group in ("coverage-1", "coverage-2"):
        (tmp_path / group).mkdir()
        (tmp_path / group / ".coverage").touch()
    # A stray file outside any group (or an empty dir) must not confuse it.
    (tmp_path / "coverage-3").mkdir()
    files = _ci_coverage.coverage_data_files(tmp_path)
    assert [f.name for f in files] == [".coverage", ".coverage"]


def test_the_upload_asks_for_the_dot_file() -> None:
    """The upload action skips dot files by default, and `.coverage` is one.

    Without `include-hidden-files: true` every group uploads nothing and the
    combine fails on every code change.
    """
    assert "include-hidden-files: true" in _job("checks")


def _measure(data_file: Path, source: Path, call: str) -> None:
    """Run one call of a tiny module under coverage, like one group's share."""
    cov = coverage.Coverage(data_file=str(data_file), config_file=False, source=[str(source.parent)])
    cov.start()
    try:
        spec = importlib.util.spec_from_file_location("half", source)
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        getattr(module, call)()
    finally:
        cov.stop()
        cov.save()


def test_two_group_parts_combine_into_the_whole_figure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two groups that each run half the code combine into full coverage.

    Each part alone covers half the functions; the combined report must count
    both halves, which is exactly what a whole-suite run would have printed.
    """
    code = tmp_path / "src" / "half.py"
    code.parent.mkdir()
    code.write_text("def one():\n    return 1\n\n\ndef two():\n    return 2\n")
    for group, call in (("coverage-1", "one"), ("coverage-2", "two")):
        (tmp_path / "art" / group).mkdir(parents=True)
        _measure(tmp_path / "art" / group / ".coverage", code, call)
    config = tmp_path / "empty.toml"
    config.write_text("")

    files = _ci_coverage.coverage_data_files(tmp_path / "art")
    total = _ci_coverage.combine_and_report(files, tmp_path / ".coverage", config)

    assert len(files) == 2
    assert total == 100.0
    assert "TOTAL" in capsys.readouterr().out


def test_the_measured_time_before_and_after_the_split_is_recorded() -> None:
    """The guide keeps the measured medians that show the split paid off."""
    guide = " ".join((ROOT / "CONTRIBUTING.md").read_text().split())
    before = re.search(r"before the split \(\d+ runs\) the median was ([\d.]+) minutes", guide)
    after = re.search(r"after it \(\d+ runs\) the median was ([\d.]+) minutes", guide)
    assert before
    assert after
    assert float(after.group(1)) < float(before.group(1))


def test_the_combine_is_told_how_many_groups_ran() -> None:
    """The aggregate hands the planned group count to the combine script."""
    assert "CI_GROUP_COUNT: ${{ needs.groups.outputs.count }}" in _job("checks-final")


def test_a_missing_group_file_fails_the_combine_and_names_the_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Group 2 of three uploaded nothing: the combine fails and says which group."""
    for group in ("coverage-1", "coverage-3"):
        (tmp_path / group).mkdir()
        (tmp_path / group / ".coverage").touch()
    monkeypatch.setenv("CI_COVERAGE_ARTIFACTS_DIR", str(tmp_path))
    monkeypatch.setenv("CI_GROUP_COUNT", "3")
    assert _ci_coverage.main() == 1
    out = capsys.readouterr().out
    assert "::error::no coverage data file from group(s) 2;" in out


def test_every_group_present_leaves_none_missing(tmp_path: Path) -> None:
    """With every group's file downloaded, no group is named."""
    for group in (1, 2):
        (tmp_path / f"coverage-{group}").mkdir()
        (tmp_path / f"coverage-{group}" / ".coverage").touch()
    assert _ci_coverage.missing_groups(tmp_path, 2) == []
    assert _ci_coverage.missing_groups(tmp_path, 3) == [3]


def test_no_uploaded_file_fails_the_combine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A run where no group uploaded coverage is a broken workflow, not a pass."""
    monkeypatch.setenv("CI_COVERAGE_ARTIFACTS_DIR", str(tmp_path))
    assert _ci_coverage.main() == 1
    assert "::error::" in capsys.readouterr().out
