"""The journal's tests lie beside the code they test, not in the shared folder (issue #6091).

The journal's own tests lie here. The exporter's tests lie with the state
module, because the exporter is that module's code (issue #5765 moved both).
"""

from __future__ import annotations

from pathlib import Path

from dev_org.entries.commands import tests_owners

HERE = Path(__file__).parent
ROOT = HERE.parents[6]
STATE_TESTS = ROOT / "src" / "dev_org" / "foundation" / "state" / "tests"
MOVED = {
    "test_log.py": HERE,
    "test_log_guide.py": HERE,
    "test_log_module_uses.py": HERE,
    "test_log_three_answers.py": HERE,
    "test_log_exporter.py": STATE_TESTS,
}


def test_no_moved_log_test_is_back_in_the_shared_folder() -> None:
    paths = {entry["path"] for entry in tests_owners.report(ROOT)["files"]}
    back = sorted(paths & {f"tests/{name}" for name in MOVED})
    assert back == [], f"move these back beside the code they test: {back}"
    missing = sorted(name for name, folder in MOVED.items() if not (folder / name).is_file())
    assert missing == [], f"these moved journal tests are gone: {missing}"


def _test_names(folder: Path) -> set[str]:
    return {path.name for path in folder.glob("test_*.py")}


def test_no_shared_test_takes_the_name_of_a_log_test() -> None:
    """A new shared test named like a journal test reads as a moved one (issue #6256)."""
    clashes = sorted(_test_names(ROOT / "tests") & _test_names(HERE))
    assert clashes == [], f"give these shared tests a name of their own: {clashes}"
