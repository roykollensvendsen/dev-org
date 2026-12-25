"""The wording of a CI hold lives apart from the hold's rules (issue #4260)."""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.core import ci_hold, ci_hold_text

SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"


def _imported(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


def test_the_text_names_held_and_released_pull_requests() -> None:
    snapshots = [{"number": 7, "ci_hold": True}, {"pr": 8, "ci_released": "abcdef1234567890"}]
    text = ci_hold_text.waiting_text("nothing to merge", snapshots)
    assert text == (
        "nothing to merge; PR #7 changes CI's workflow files and waits for the operator; "
        "PR #8 changes CI's workflow files; released by the owner at abcdef123456"
    )


def test_a_pass_without_a_hold_keeps_its_reason() -> None:
    assert ci_hold_text.waiting_text("armed PR #3", [{"number": 3}]) == "armed PR #3"


def test_the_text_module_imports_nothing_from_dev_org() -> None:
    imported = _imported(SRC / "core" / "ci_hold_text.py")
    assert not {name for name in imported if name.startswith("dev_org")}


def test_the_hold_keeps_no_copy_of_the_wording() -> None:
    for name in ("waiting_text", "WAITS_TEXT", "RELEASED_TEXT"):
        assert not hasattr(ci_hold, name)


def test_the_stall_watch_names_a_hold_without_the_hold_rules() -> None:
    imported = _imported(SRC / "core" / "stall" / "watch.py")
    assert "dev_org.core.ci_hold" not in imported
    assert "dev_org.core.ci_hold_text" in imported
