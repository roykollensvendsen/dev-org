"""The wording of a CI hold lives apart from the hold's decisions (issue #4260)."""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.core import ci_hold, ci_hold_text
from dev_org.core.stall import watch

SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            names |= {node.module, *(f"{node.module}.{a.name}" for a in node.names)}
        elif isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
    return names


def test_the_hold_text_module_imports_nothing_from_dev_org() -> None:
    assert not [n for n in _imports(SRC / "core" / "ci_hold_text.py") if n.startswith("dev_org")]


def test_ci_hold_keeps_no_copy_of_the_wording() -> None:
    for name in ("waiting_text", "WAITS_TEXT", "RELEASED_TEXT"):
        assert not hasattr(ci_hold, name)
        assert name in ci_hold_text.__all__


def test_the_stall_watch_words_a_hold_without_importing_ci_hold() -> None:
    assert "dev_org.core.ci_hold" not in _imports(SRC / "core" / "stall" / "watch.py")
    assert watch.ci_hold_text.waiting_text is ci_hold_text.waiting_text


def test_a_held_and_a_released_pull_request_are_both_named() -> None:
    snapshots = [{"number": 7, "ci_hold": True}, {"pr": 8, "ci_released": "abcdef1234567890"}]
    text = ci_hold_text.waiting_text("nothing to merge", snapshots)
    assert text == (
        "nothing to merge; PR #7 changes CI's workflow files and waits for the operator; "
        "PR #8 changes CI's workflow files; released by the owner at abcdef123456"
    )
    assert ci_hold_text.waiting_text("nothing to merge", [{"number": 9}]) == "nothing to merge"
