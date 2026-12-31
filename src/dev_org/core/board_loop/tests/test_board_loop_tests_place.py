"""The board loop's tests lie beside the code they test, not in the shared folder (issue #6185).

The test that every open issue is picked or named with a reason imports the
board loop alone, so it lies here and nothing in the shared folder names it.
"""

from __future__ import annotations

from pathlib import Path

from dev_org.commands import tests_owners
from dev_org.core.module_tests import read_modules

HERE = Path(__file__).parent
ROOT = HERE.parents[4]
MOVED = ("test_every_issue_has_a_reason.py",)
# The guide's and the uses list's tests read other modules too, so they are not held to one import (issue #6242).
GUARDS = ("test_board_loop_guide.py", "test_board_loop_module_uses.py")
EVERY = MOVED + GUARDS


def test_no_moved_board_loop_test_is_back_in_the_shared_folder() -> None:
    paths = {entry["path"] for entry in tests_owners.report(ROOT)["files"]}
    back = sorted(paths & {f"tests/{name}" for name in EVERY})
    assert back == [], f"move these back beside the code they test: {back}"
    missing = sorted(name for name in EVERY if not (HERE / name).is_file())
    assert missing == [], f"these moved board loop tests are gone: {missing}"


def test_each_moved_test_imports_the_board_loop_alone() -> None:
    names = [module.name for module in read_modules(ROOT)]
    imports = {name: dict(tests_owners.imported_modules(HERE / name, names)) for name in MOVED}
    assert imports == {name: {"dev_org.core.board_loop": 1} for name in MOVED}


def test_nothing_in_the_shared_folder_names_a_moved_test() -> None:
    shared = ROOT / "tests"
    naming = sorted(
        path.relative_to(ROOT).as_posix()
        for path in shared.rglob("*.py")
        if any(Path(name).stem in path.read_text(encoding="utf-8") for name in EVERY)
    )
    assert naming == [], f"these shared files still name a moved test: {naming}"
