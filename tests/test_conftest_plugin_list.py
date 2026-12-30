"""The shared test setup names its plugins one per line, in order (issue #5389).

Two pull requests that each added a plugin to a one-line list changed the
same line, so git could not join them and PR #5387 went back to its engine.
With one name per line in sorted order, two additions land on different
lines and the merge joins them.
"""

from __future__ import annotations

import ast
from pathlib import Path

CONFTEST = Path(__file__).resolve().parents[1] / "conftest.py"


def _plugin_list(source: str) -> ast.List:
    """The ``pytest_plugins`` list of a conftest's ``source``."""
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "pytest_plugins" for target in node.targets
        ):
            assert isinstance(node.value, ast.List)
            return node.value
    missing = "conftest.py sets no pytest_plugins list"
    raise AssertionError(missing)


def _layout_problems(source: str) -> list[str]:
    """What keeps the list of ``source`` from merging cleanly; empty when nothing does."""
    plugins = _plugin_list(source)
    names = [ast.literal_eval(item) for item in plugins.elts]
    lines = [item.lineno for item in plugins.elts]
    problems = []
    if len(set(lines)) != len(lines) or plugins.lineno in lines:
        problems.append("two plugins, or the opening bracket and a plugin, share a line")
    if names != sorted(names):
        problems.append(f"the plugins are not in sorted order: {names}")
    return problems


def test_the_conftest_names_one_plugin_per_line_in_order() -> None:
    assert _layout_problems(CONFTEST.read_text(encoding="utf-8")) == []


def test_a_one_line_list_is_refused() -> None:
    assert _layout_problems('pytest_plugins = ["a", "b"]\n')


def test_an_unsorted_list_is_refused() -> None:
    assert _layout_problems('pytest_plugins = [\n    "b",\n    "a",\n]\n')
