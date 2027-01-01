"""The merge conflict tests lie in the merge folder, not the shared one (issue #6208)."""

from __future__ import annotations

from pathlib import Path

from dev_org.core.plan.modules import maintainers
from dev_org.entries.commands import tests_owners

HERE = Path(__file__).parent
ROOT = maintainers.default_root()
MOVED = "test_merge_conflicts.py"


def _test_names(path: Path) -> list[str]:
    """The test functions a file defines, read from its text."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line for line in lines if line.startswith("def test_")]


def test_the_test_owners_list_no_merge_conflict_file_in_the_shared_folder() -> None:
    paths = {entry["path"] for entry in tests_owners.report(ROOT)["files"]}

    assert "tests/test_architecture.py" in paths
    assert f"tests/{MOVED}" not in paths
    assert not (ROOT / "tests" / MOVED).exists()


def test_the_moved_file_keeps_its_twenty_four_tests() -> None:
    assert len(_test_names(HERE / MOVED)) == 24


GATES = "test_merge_gates.py"


def test_the_merge_gate_tests_lie_in_the_merge_folder_only() -> None:
    """The gate tests sit beside the merge code, and the shared folder holds no copy (issue #6262)."""
    paths = {entry["path"] for entry in tests_owners.report(ROOT)["files"]}

    assert (HERE / GATES).is_file()
    assert f"tests/{GATES}" not in paths
    assert not (ROOT / "tests" / GATES).exists()


def test_the_moved_gate_file_keeps_its_forty_seven_tests() -> None:
    assert len(_test_names(HERE / GATES)) == 47


def test_the_test_wide_fixtures_still_reach_the_moved_file() -> None:
    """The fixtures come from the repository's own conftest, which sits above both folders."""
    conftest = ROOT / "conftest.py"

    assert conftest.is_file()
    assert HERE.resolve().is_relative_to(conftest.parent.resolve())
    assert not (ROOT / "tests" / "conftest.py").exists()
