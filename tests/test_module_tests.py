"""The terminal view's list of its own tests stays true (issue #3188, epic #1026).

The view's ``module.toml`` names the tests a delivery on the view runs and
times. A name that points at nothing would make that run and its time look
smaller than they are, so every listed folder or file must exist.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "src" / "dev_org" / "entries" / "tui" / "module.toml"


def missing_tests(module_file: Path, root: Path) -> list[str]:
    """Return the listed test paths of ``module_file`` that do not exist."""
    declared = tomllib.loads(module_file.read_text(encoding="utf-8"))
    listed = declared["module"].get("tests", [])
    return [name for name in listed if not (root / name).exists()]


def test_view_lists_its_own_tests() -> None:
    declared = tomllib.loads(MODULE.read_text(encoding="utf-8"))
    assert declared["module"].get("tests"), "the view names no tests of its own"


def test_every_listed_view_test_exists() -> None:
    assert missing_tests(MODULE, ROOT) == []


def test_a_missing_listed_test_is_named(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_here.py").write_text("", encoding="utf-8")
    module_file = tmp_path / "module.toml"
    module_file.write_text(
        '[module]\nname = "x"\ntests = ["tests/test_here.py", "tests/test_gone.py"]\n',
        encoding="utf-8",
    )
    assert missing_tests(module_file, tmp_path) == ["tests/test_gone.py"]
