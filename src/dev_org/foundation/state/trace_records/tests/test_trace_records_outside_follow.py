"""The trace readers stay outside the follow module (issue #5510).

They import only the state layer. While they sat in ``follow``, every module
that read the trace counted as reaching all that ``follow`` reaches, which
raised the coupling measure. This guard keeps the old paths from coming back.
"""

from __future__ import annotations

import ast
import pathlib

SRC = pathlib.Path(__file__).resolve().parents[6] / "src" / "dev_org"
MOVED = ("trace", "recovery", "trace_tail")
OLD_PATHS = frozenset(f"dev_org.service.journal.follow.{name}" for name in MOVED)
ALLOWED_TOP = ("dev_org.foundation.state", "dev_org.foundation.state.trace_records")


def _imported(tree: ast.AST) -> list[str]:
    """Every dev_org module a parsed file imports, ``from x import y`` read as both ``x`` and ``x.y``."""
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
            names.extend(f"{node.module}.{alias.name}" for alias in node.names)
    return [name for name in names if name.startswith("dev_org")]


def old_path_imports(root: pathlib.Path) -> list[str]:
    """``file: module`` for each import of a trace reader by its old place under follow."""
    found: list[str] = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        found.extend(f"{path.relative_to(root)}: {name}" for name in _imported(tree) if name in OLD_PATHS)
    return found


def test_no_module_imports_a_trace_reader_from_follow() -> None:
    assert old_path_imports(SRC) == []


def test_the_old_files_are_gone_from_follow() -> None:
    assert [name for name in MOVED if (SRC / "service" / "journal" / "follow" / f"{name}.py").exists()] == []


def test_the_guard_finds_an_old_path(tmp_path: pathlib.Path) -> None:
    lines = (
        "from dev_org.service.journal.follow import trace",
        "import dev_org.service.journal.follow.recovery",
        "from dev_org.service.journal.follow import needs",
    )
    (tmp_path / "reader.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert old_path_imports(tmp_path) == [
        "reader.py: dev_org.service.journal.follow.trace",
        "reader.py: dev_org.service.journal.follow.recovery",
    ]


def test_the_trace_readers_import_only_the_state_layer() -> None:
    folder = SRC / "foundation" / "state" / "trace_records"
    for path in sorted(folder.glob("*.py")):
        names = _imported(ast.parse(path.read_text(encoding="utf-8")))
        outside = [name for name in names if not name.startswith(ALLOWED_TOP)]
        assert outside == [], f"{path.name} imports {outside}"
