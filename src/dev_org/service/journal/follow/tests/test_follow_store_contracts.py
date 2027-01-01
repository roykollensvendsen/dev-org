"""The follow module takes only the small record contracts it reads (issue #5182).

MOD-R9: a module names the contract it relies on. ``dev_org.service.journal.follow`` reads the
watch state, the trace and the attempt records, so no file under it may take
the whole ``Store``; it takes the per-record contracts instead.
"""

from __future__ import annotations

import ast
import pathlib

FOLLOW = pathlib.Path(__file__).resolve().parents[6] / "src" / "dev_org" / "service" / "journal" / "follow"
WHOLE_STORE_MODULES = {"dev_org.foundation.state", "dev_org.foundation.state.store"}


def _whole_store_imports(path: pathlib.Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.module not in WHOLE_STORE_MODULES:
            continue
        found.extend(f"{path.name}:{node.lineno}" for alias in node.names if alias.name == "Store")
    return found


def test_no_follow_file_takes_the_whole_store() -> None:
    files = sorted(FOLLOW.rglob("*.py"))
    assert files
    offenders = [hit for path in files for hit in _whole_store_imports(path)]
    assert offenders == []
