"""The wording of a CI hold lives apart from the hold's decisions (issue #4260)."""

from __future__ import annotations

import ast
import pathlib

from dev_org.core import ci_hold, ci_hold_text
from dev_org.core.stall import watch

HEAD = "0123456789abcdef"


def _imports(module: object) -> set[str]:
    tree = ast.parse(pathlib.Path(str(getattr(module, "__file__", ""))).read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            found |= {f"{node.module}.{alias.name}" for alias in node.names}
        elif isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
    return found


def test_the_wording_names_held_and_released_pull_requests() -> None:
    snapshots: list[dict[str, object]] = [
        {"number": 7, "ci_hold": True},
        {"pr": 8, "ci_released": HEAD},
        {"number": 9},
    ]
    text = ci_hold_text.waiting_text("nothing to merge", snapshots)
    assert text == (
        f"nothing to merge; PR #7 {ci_hold_text.WAITS_TEXT}; PR #8 {ci_hold_text.RELEASED_TEXT} {HEAD[:12]}"
    )


def test_without_a_hold_the_reason_stands_alone() -> None:
    assert ci_hold_text.waiting_text("nothing to merge", [{"number": 9}]) == "nothing to merge"


def test_the_wording_imports_nothing_from_dev_org() -> None:
    assert not {name for name in _imports(ci_hold_text) if name.startswith("dev_org")}


def test_the_hold_keeps_no_copy_of_the_wording() -> None:
    assert not {"waiting_text", "WAITS_TEXT", "RELEASED_TEXT"} & set(vars(ci_hold))


def test_the_stall_watch_words_a_hold_without_the_hold_module() -> None:
    names = _imports(watch)
    assert "dev_org.core.ci_hold" not in names
    assert "dev_org.core.ci_hold_text" in names
