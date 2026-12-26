"""The gate refuses a change whose groups' junit totals miss the suite (#4920).

The aggregate job adds every test case across the groups' junit files and fails
when the sum differs from the count the planning job collected. These tests pin
the sum over real junit-shaped files and the failure the workflow turns red on,
so an edit cannot quietly let a dropped test pass the gate.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).parent.parent
_spec = importlib.util.spec_from_file_location(  # scripts/ is not a package
    "ci_test_count", ROOT / "scripts" / "ci_test_count.py"
)
_ci_test_count = importlib.util.module_from_spec(_spec)
assert _spec is not None
assert _spec.loader is not None
_spec.loader.exec_module(_ci_test_count)


def _write_junit(directory: Path, name: str, cases: int, skipped: int = 0) -> Path:
    """A junit file with ``cases`` test cases, ``skipped`` of them skipped."""
    body = "".join(f'<testcase classname="m" name="t{i}"/>\n' for i in range(cases - skipped))
    body += "".join(f'<testcase classname="m" name="s{i}"><skipped/></testcase>\n' for i in range(skipped))
    path = directory / name
    path.write_text(
        f'<testsuites><testsuite name="m" tests="{cases}">{body}</testsuite></testsuites>',
        encoding="utf-8",
    )
    return path


def test_the_groups_sum_to_the_collected_count(tmp_path) -> None:
    """Three junit files whose cases add to the suite count pass the gate."""
    for group in ("1", "2", "3"):
        _write_junit(tmp_path, f"junit-{group}.xml", cases=4)
    assert _ci_test_count.sum_test_cases(tmp_path) == 12
    assert _ci_test_count.main(["ci_test_count.py", str(tmp_path), "12"]) == 0


def test_a_group_that_dropped_tests_fails_the_gate(tmp_path) -> None:
    """A shortfall — one group ran fewer than it should — turns the gate red."""
    _write_junit(tmp_path, "junit-1.xml", cases=4)
    _write_junit(tmp_path, "junit-2.xml", cases=3)  # one test ran nowhere
    assert _ci_test_count.main(["ci_test_count.py", str(tmp_path), "8"]) == 1


def test_a_doubled_test_also_fails_the_gate(tmp_path) -> None:
    """A test running in two groups is as wrong as one running in none."""
    _write_junit(tmp_path, "junit-1.xml", cases=5)
    _write_junit(tmp_path, "junit-2.xml", cases=3)
    assert _ci_test_count.main(["ci_test_count.py", str(tmp_path), "7"]) == 1


def test_no_junit_files_means_nothing_ran(tmp_path) -> None:
    """A group that uploaded no junit reports zero cases and fails the gate."""
    assert _ci_test_count.sum_test_cases(tmp_path) == 0
    assert _ci_test_count.main(["ci_test_count.py", str(tmp_path), "5"]) == 1


def test_skipped_tests_still_count_as_collected(tmp_path) -> None:
    """A skipped test is still a case the suite collected, so it counts."""
    _write_junit(tmp_path, "junit-1.xml", cases=3, skipped=1)
    assert _ci_test_count.main(["ci_test_count.py", str(tmp_path), "3"]) == 0


def test_a_non_whole_collected_count_is_refused(tmp_path) -> None:
    """A malformed count never passes silently; it is an error of its own."""
    _write_junit(tmp_path, "junit-1.xml", cases=3)
    assert _ci_test_count.main(["ci_test_count.py", str(tmp_path), "three"]) == 2
