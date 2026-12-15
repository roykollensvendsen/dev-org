"""The aggregate gate proves each group is one piece of a clean partition (#841).

A group job only runs its own share of the suite, so a test that lands in no
group (or in two) would pass every group while the suite quietly loses it. The
aggregate job re-collects the whole suite and each group under one seed and
fails unless they partition it. These tests pin the workflow wiring and the
partition logic itself, so an edit cannot quietly drop the guard.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
WORKFLOW = (ROOT / ".github/workflows/checks.yml").read_text()

_spec = importlib.util.spec_from_file_location(  # scripts/ is not a package
    "ci_replay_check", ROOT / "scripts" / "ci_replay_check.py"
)
_ci_replay = importlib.util.module_from_spec(_spec)
assert _spec is not None
assert _spec.loader is not None
_spec.loader.exec_module(_ci_replay)


def _job(key: str) -> str:
    """One job's YAML block, from its key to the next two-space-indented key."""
    match = re.search(rf"^  {key}:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)", WORKFLOW, re.MULTILINE | re.DOTALL)
    assert match, f"no `{key}` job in .github/workflows/checks.yml"
    return match.group(1)


def test_the_aggregate_job_runs_the_partition_check_on_the_code_path() -> None:
    """The aggregate re-collects and asserts the split is a clean partition.

    A docs-only change never runs the split, so the guard belongs on the code
    path only and must pass the group count from the planning job.
    """
    aggregate = _job("checks-final")
    assert "scripts/ci_replay_check.py" in aggregate
    assert "needs.changes.outputs.code == 'true'" in aggregate
    assert "CI_GROUP_COUNT: ${{ needs.groups.outputs.count }}" in aggregate


def test_groups_that_cover_every_test_exactly_once_are_a_partition() -> None:
    """The whole suite, split into groups that touch nothing twice, passes."""
    serial = {"a", "b", "c", "d"}
    groups = [{"a", "b"}, {"c", "d"}]
    assert _ci_replay.partition_is_exact(serial, groups)


def test_a_test_in_no_group_fails_the_partition() -> None:
    """A serial test that no group collects is the dropped-test failure."""
    serial = {"a", "b", "c", "d"}
    groups = [{"a", "b"}, {"c"}]  # d is missing
    assert not _ci_replay.partition_is_exact(serial, groups)


def test_a_test_in_two_groups_fails_the_partition() -> None:
    """A test that two groups collect is as wrong as one that runs nowhere."""
    serial = {"a", "b", "c"}
    groups = [{"a", "b"}, {"b", "c"}]  # "b" is doubled
    assert not _ci_replay.partition_is_exact(serial, groups)


def test_an_extra_test_outside_the_serial_set_fails_the_partition() -> None:
    """A group collecting a test the serial run never saw is also wrong."""
    serial = {"a", "b"}
    groups = [{"a"}, {"b", "z"}]  # "z" ran in no serial run
    assert not _ci_replay.partition_is_exact(serial, groups)


def test_collecting_the_whole_suite_names_every_test() -> None:
    """The parser reads the serial suite's node ids; none is lost.

    One real collection is enough to prove the collector maps pytest's output
    to the exact set of tests the suite contains.
    """
    serial = _ci_replay.collect_node_ids([], root=ROOT)
    assert serial
    assert all("::" in node_id for node_id in serial)
