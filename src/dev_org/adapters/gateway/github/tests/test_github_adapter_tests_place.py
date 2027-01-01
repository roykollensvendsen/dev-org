"""The GitHub adapter's three tests lie in its own folder, not the shared one (issue #6595)."""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.entries.commands import tests_owners

HERE = Path(__file__).parent
ROOT = HERE.parents[5]
MOVED = ("test_github_adapter.py", "test_github_adapter_split.py", "test_github_adapter_uses.py")


def test_the_test_owners_list_no_github_adapter_test_in_the_shared_folder() -> None:
    paths = {entry["path"] for entry in tests_owners.report(ROOT)["files"]}
    assert paths, "the owners report read no shared tests; ROOT is wrong"
    assert not paths & {f"tests/{name}" for name in MOVED}
    assert all((HERE / name).is_file() for name in MOVED)


def test_no_shared_test_imports_a_moved_github_adapter_test() -> None:
    old = {f"tests.{Path(name).stem}" for name in MOVED}
    importing = [
        path.relative_to(ROOT).as_posix() for path in (ROOT / "tests").rglob("*.py") if _imported(path) & old
    ]
    assert importing == []


def _imported(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
    return found
