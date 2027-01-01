"""A change to a shared test runs the readers table test locally (issue #6612).

PR #6592 added a shared test that read decisions/, docs/ and skills/ without a
row in the readers table. Its local checks passed three times while CI was red.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery import local_tests

if TYPE_CHECKING:
    import pathlib

TABLE_TEST = "tests/test_import_reach.py"


def _project(root: pathlib.Path) -> pathlib.Path:
    """A checkout with the table test and a new shared test that imports nothing of it."""
    for module in ("clock", "core"):
        (root / "src" / "dev_org" / module).mkdir(parents=True)
        (root / "src" / "dev_org" / module / "__init__.py").write_text("X = 1\n", encoding="utf-8")
    (root / "src" / "dev_org" / "core" / "import_reach.py").write_text("X = 1\n", encoding="utf-8")
    (root / "tests").mkdir()
    # Each test imports the reach rule, so no change but its own picks it through imports.
    reach = "from dev_org.core import import_reach\n"
    (root / TABLE_TEST).write_text(reach, encoding="utf-8")
    (root / "tests" / "test_pages.py").write_text(reach + 'PAGES = ROOT / "docs"\n', encoding="utf-8")
    return root


def test_a_new_shared_test_file_runs_the_readers_table_test(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    chosen = local_tests.local_tests(["tests/test_pages.py"], root)
    assert TABLE_TEST in chosen
    assert "tests/test_pages.py" in chosen


def test_an_edit_to_the_readers_table_runs_the_readers_table_test(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    assert TABLE_TEST in local_tests.local_tests(["tests/path_readers.toml"], root)


def test_a_source_change_alone_does_not_run_the_readers_table_test(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    assert TABLE_TEST not in local_tests.local_tests(["src/dev_org/clock/__init__.py"], root)
