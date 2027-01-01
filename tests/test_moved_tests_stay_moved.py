"""A test moved into its module's folder stays there (issue #6271).

A module's folder holds its code and its tests (MOVED is the list of tests
that left the shared folder). A copy left behind, or one brought back by a
pull request written before the move, would run twice and pull a change to
the module into the shared folder again.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / "tests"
#: Each moved test file, and the folder it lies in now, from the repository root.
MOVED = {
    "test_flow_guide.py": "src/dev_org/core/observe/flow/flow/tests",
    "test_policy_guide.py": "src/dev_org/foundation/policy/tests",
    "test_policy_module_uses.py": "src/dev_org/foundation/policy/tests",
}


def back_in_shared(shared: Path, moved: dict[str, str]) -> list[str]:
    """The moved test files that lie in the shared folder again."""
    return sorted(name for name in moved if (shared / name).exists())


def test_no_moved_test_is_back_in_the_shared_folder() -> None:
    back = back_in_shared(SHARED, MOVED)
    assert back == [], f"these tests belong in their module's folder: {[f'{MOVED[n]}/{n}' for n in back]}"


def test_each_moved_test_lies_in_its_new_folder() -> None:
    assert [name for name, folder in MOVED.items() if not (ROOT / folder / name).is_file()] == []


def test_a_moved_test_back_in_the_shared_folder_is_named(tmp_path: Path) -> None:
    (tmp_path / "test_flow_guide.py").write_text("")
    (tmp_path / "test_other.py").write_text("")
    assert back_in_shared(tmp_path, MOVED) == ["test_flow_guide.py"]
