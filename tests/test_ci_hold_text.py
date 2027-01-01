"""The CI hold's wording lives in a module that needs nothing from dev_org (issue #4938)."""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.core.merge.gate import ci_hold, ci_hold_text

SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"


def _dev_org_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return {name for name in names if name.startswith("dev_org")}


def test_text_module_imports_nothing_from_dev_org() -> None:
    assert _dev_org_imports(SRC / "core" / "merge" / "gate" / "ci_hold_text.py") == set()


def test_ci_hold_offers_none_of_the_wording() -> None:
    """The wording is reached through its own module only (issue #4939)."""
    for name in ci_hold_text.__all__:
        assert not hasattr(ci_hold, name)
        assert name not in ci_hold.__all__


def test_stall_watch_takes_the_text_module_not_the_hold() -> None:
    names = _dev_org_imports(SRC / "core" / "observe" / "watch" / "stall" / "watch.py")
    source = (SRC / "core" / "observe" / "watch" / "stall" / "watch.py").read_text(encoding="utf-8")
    assert "ci_hold_text" in source
    assert "dev_org.core.merge.gate.ci_hold" not in names
    assert "ci_hold," not in source


def test_waiting_text_names_held_and_released_pulls() -> None:
    snapshots = [{"number": 7, "ci_hold": True}, {"pr": 8, "ci_released": "abcdef1234567890"}]
    text = ci_hold_text.waiting_text("waits", snapshots)
    assert text == (
        f"waits; PR #7 {ci_hold_text.WAITS_TEXT}; PR #8 {ci_hold_text.RELEASED_TEXT} abcdef123456"
    )
    assert ci_hold_text.waiting_text("waits", []) == "waits"
