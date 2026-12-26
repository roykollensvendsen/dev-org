"""The CI group count comes from durations, with a safe fallback (#840).

The workflow's planning job turns the committed durations into a group
count; these tests pin the pure computation and the read of the durations
file, so a corridor change in either place cannot silently send the suite
to zero groups or to a count the account cannot run.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).parent.parent
_spec = importlib.util.spec_from_file_location(  # scripts/ is not a package
    "ci_groups", ROOT / "scripts" / "ci_groups.py"
)
_ci_groups = importlib.util.module_from_spec(_spec)
assert _spec is not None
assert _spec.loader is not None
_spec.loader.exec_module(_ci_groups)


def _count(total: float, target: int = 3, cap: int = 4) -> int:
    """The group count for a total, keeping the two settings defaulted."""
    return _ci_groups.group_count(total, target, cap)


def test_count_rounds_a_suite_up_to_the_target_time() -> None:
    """A suite just over a whole multiple of the target takes the next group."""
    assert _count(180.0) == 1  # exactly one group
    assert _count(359.0) == 2  # just over three minutes
    assert _count(541.0) == 4  # rounds three and a bit up to four


def test_count_is_capped_at_the_ceiling() -> None:
    """A huge suite cannot take more groups than the ceiling allows."""
    assert _count(1_000_000.0) == 4


def test_count_never_goes_below_one() -> None:
    """A missing or empty measure still runs at least one group."""
    assert _count(0.0) == 1
    assert _count(-5.0) == 1
    assert _count(180.0, target=0) == 1


def test_load_total_reads_the_committed_durations_file() -> None:
    """The committed file parses and sums to a positive total."""
    total = _ci_groups.load_total(ROOT / ".test_durations")
    assert total is not None
    assert total > 0


def test_load_total_is_none_for_a_missing_or_broken_file(tmp_path) -> None:
    """An unreadable file leads to the one-group fallback, not a crash."""
    assert _ci_groups.load_total(tmp_path / "absent.json") is None
    broken = tmp_path / "broken.json"
    broken.write_text("this is not json")
    assert _ci_groups.load_total(broken) is None
    # A JSON body that is not a duration map is equally unreadable.
    not_a_map = tmp_path / "not.json"
    not_a_map.write_text("[1, 2, 3]")
    assert _ci_groups.load_total(not_a_map) is None


def test_a_missing_file_falls_back_to_one_group_and_says_so(tmp_path, monkeypatch, capsys) -> None:
    """The planning job reports the fallback and never writes zero groups.

    The criterion is that a missing durations file still runs one group and
    the job says so in its log. The script writes the pair the workflow reads
    from, and the notice appears on the run's log.
    """
    output_file = tmp_path / "out.txt"
    monkeypatch.setenv("CI_DURATIONS_PATH", str(tmp_path / "absent.json"))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
    assert _ci_groups.main() == 0
    logged = capsys.readouterr().out
    assert "missing or unreadable" in logged
    lines = output_file.read_text().splitlines()
    assert "count=1" in lines
    assert "matrix=[1]" in lines


def test_a_measured_file_writes_the_capped_count(tmp_path, monkeypatch) -> None:
    """With durations present the workflow receives count and matrix together."""
    durations = tmp_path / "durations.json"
    durations.write_text('{"a": 120.0, "b": 60.0}')  # 3 minutes, one group
    output_file = tmp_path / "out.txt"
    monkeypatch.setenv("CI_DURATIONS_PATH", str(durations))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
    assert _ci_groups.main() == 0
    lines = output_file.read_text().splitlines()
    assert "count=1" in lines
    assert "matrix=[1]" in lines


def test_count_collected_reads_the_summary_line_of_a_collect_only_run() -> None:
    """The count is the summary's number, never the ids or a warnings section."""
    run = "tests/a.py::test_one\ntests/a.py::test_two\n\n2 tests collected in 0.1s\n"
    assert _ci_groups.count_collected(run) == 2
    assert _ci_groups.count_collected("1 test collected in 0.1s") == 1
    assert _ci_groups.count_collected("3/5 tests collected (2 deselected) in 0.2s") == 3
    assert _ci_groups.count_collected("ERROR collecting tests/a.py") is None


def test_the_planning_job_passes_the_collected_count_next_to_the_groups(tmp_path, monkeypatch) -> None:
    """The collection file's count reaches the job outputs as ``tests``.

    The planning job collects the suite once and saves the output; the script
    then hands the count on beside the group count, for the aggregate gate.
    """
    collected = tmp_path / "collected.txt"
    collected.write_text("tests/a.py::test_one\n\n1234 tests collected in 5.6s\n")
    output_file = tmp_path / "out.txt"
    monkeypatch.setenv("CI_DURATIONS_PATH", str(tmp_path / "absent.json"))
    monkeypatch.setenv("CI_COLLECTED_PATH", str(collected))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
    assert _ci_groups.main() == 0
    lines = output_file.read_text().splitlines()
    assert "count=1" in lines
    assert "tests=1234" in lines


def test_a_collection_without_a_count_fails_the_planning_job(tmp_path, monkeypatch, capsys) -> None:
    """A broken collection is an error, never a silent zero the gate trusts."""
    collected = tmp_path / "collected.txt"
    collected.write_text("ERROR collecting tests/a.py\n")
    monkeypatch.setenv("CI_DURATIONS_PATH", str(tmp_path / "absent.json"))
    monkeypatch.setenv("CI_COLLECTED_PATH", str(collected))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out.txt"))
    assert _ci_groups.main() == 1
    assert "no test count" in capsys.readouterr().out
