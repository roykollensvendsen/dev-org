"""The follow module keeps the tests of its printed view, and a change to it runs them (issue #5984)."""

from __future__ import annotations

from pathlib import Path

from dev_org.core.delivery.checks.import_reach import direct_tests
from dev_org.core.delivery.checks.module_tests import classify, read_modules

ROOT = Path(__file__).resolve().parents[6]
FOLDER = "src/dev_org/service/journal/follow"
OWN_TESTS = f"{FOLDER}/tests"
VIEW_TESTS = (
    "test_follow.py",
    "test_follow_until.py",
    "test_follow_view.py",
    "test_follow_stream.py",
    "test_follow_same_lines.py",
)


def _chosen(changed: str) -> set[str]:
    """The tests CI runs for a pull request that changes this one file."""
    result = classify([changed], "pull_request", read_modules(ROOT))
    assert result["code"] == "false", "the whole suite would run"
    return set(result["tests"].split())


def _covered(test: str, chosen: set[str]) -> bool:
    """Whether the choice names the test file, or a folder it lies in."""
    return any(f"{test}/".startswith(f"{path}/") for path in chosen)


def test_the_view_tests_lie_in_the_follow_folder_alone() -> None:
    assert [name for name in VIEW_TESTS if not (ROOT / OWN_TESTS / name).is_file()] == []
    assert [name for name in VIEW_TESTS if (ROOT / "tests" / name).exists()] == []


def test_a_follow_change_runs_the_moved_tests() -> None:
    (module,) = [module for module in read_modules(ROOT) if module.folder == FOLDER]
    assert OWN_TESTS in module.tests
    assert [name for name in module.tests if not (ROOT / name).exists()] == []
    assert OWN_TESTS in _chosen(f"{FOLDER}/steps.py")


def test_a_follow_change_runs_every_test_that_imports_the_module() -> None:
    """A test still in the shared folder is not lost now that the module chooses its own tests."""
    chosen = _chosen(f"{FOLDER}/steps.py")
    importing = direct_tests([f"{FOLDER}/__init__.py"], ROOT)
    missing = [test for test in importing if not _covered(test, chosen)]
    assert missing == [], f"add to the tests in {FOLDER}/module.toml: {missing}"
    # Taken off the list, the module's own folder leaves its tests uncovered again.
    fewer = chosen - {OWN_TESTS}
    assert "src/dev_org/service/journal/follow/tests/test_follow_needs.py" in [
        test for test in importing if not _covered(test, fewer)
    ]
