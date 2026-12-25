"""The Rust quality reader lives in one folder, under no old address (issue #4229)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENTS = ROOT / "src" / "dev_org" / "agents"
HELPERS = ("coverage", "functions", "imports")
#: Built from parts, so this file does not itself name an old address.
OLD_NAME = re.compile("quality_rust_" + "(" + "|".join(HELPERS) + ")")
OLD_FILES = ("quality_rust.py", *(f"quality_rust_{helper}.py" for helper in HELPERS))


def test_the_rust_reader_is_one_folder_and_its_old_files_are_gone() -> None:
    """Issue #4229 AC1: the four files sit in one folder, and none is left beside it."""
    found = sorted(p.name for p in (AGENTS / "quality_rust").glob("*.py"))
    assert found == ["__init__.py", "coverage.py", "functions.py", "imports.py"]
    assert [name for name in OLD_FILES if (AGENTS / name).exists()] == []


def _names_old_address(path: Path) -> bool:
    if not path.is_file() or "__pycache__" in path.parts:
        return False
    return OLD_NAME.search(path.read_text(encoding="utf-8", errors="replace")) is not None


def test_no_source_test_or_document_names_an_old_helper_address() -> None:
    """Issue #4229 AC2: src, tests and docs name only the folder's new addresses."""
    found = [p for top in ("src", "tests", "docs") for p in (ROOT / top).rglob("*") if _names_old_address(p)]
    assert found == []
