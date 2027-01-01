"""The gateway names keep tags through core/branches.py, never core/keep.py (issue #1992).

``keep_tag`` and ``REPLACED_PREFIX`` are branch-naming rules. They moved down
into ``dev_org.model.names.branches`` so the GitHub folder and the scenario board stop
importing the keep module, one of the upward imports epic #1608 removes.
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dev_org.core.board.loop import keep
from dev_org.model.names import branches

_SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"
_GATEWAY_FILES = ("adapters/gateway/github_dir.py", "adapters/gateway/scenario/board.py")


def _imported_modules(path: Path) -> set[str]:
    """Every module a file imports, with ``from a import b`` read as ``a.b`` too."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


@pytest.mark.parametrize("relative", _GATEWAY_FILES)
def test_gateway_file_does_not_import_core_keep(relative: str) -> None:
    imported = _imported_modules(_SRC / relative)
    assert "dev_org.core.board.loop.keep" not in imported, (
        f"{relative} imports dev_org.core.board.loop.keep again"
    )


def test_keep_reexports_the_names_branches_owns() -> None:
    assert keep.keep_tag is branches.keep_tag
    assert keep.REPLACED_PREFIX == branches.REPLACED_PREFIX == "replaced"
    assert keep.PARTIAL_PREFIX == branches.PARTIAL_PREFIX == "partial"


def test_keep_tag_names_the_subject_and_time() -> None:
    when = datetime(2026, 12, 20, 1, 2, 3, tzinfo=UTC)
    tag = branches.keep_tag(branches.REPLACED_PREFIX, "devorg/1992-x", when)
    assert tag == "replaced/devorg/1992-x/20261220T010203Z"


def test_check_catches_a_reintroduced_import(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text("from dev_org.core import keep\n", encoding="utf-8")
    assert "dev_org.core.keep" in _imported_modules(bad)
