"""The core package offers no name from the merge step (issue #2346, after issue #1637).

The module map named the core package's import of the merge step as the
strongest tie in the import graph. Callers now import from
``dev_org.core.merge.steps.merge``, so a change to merging leaves every other importer
of ``dev_org.core`` alone. These tests fail if the tie comes back.
"""

from __future__ import annotations

import ast
import pathlib
import types
from typing import TYPE_CHECKING

from dev_org import core
from dev_org.core.merge.steps import merge

if TYPE_CHECKING:
    import pytest

CORE_INIT = pathlib.Path(core.__file__)


def _from_merge(value: object) -> bool:
    """Whether ``value`` was defined in the merge step or one of its modules."""
    if isinstance(value, types.ModuleType):
        return False
    module = getattr(value, "__module__", None) or ""
    return module == merge.__name__ or module.startswith(merge.__name__ + ".")


def merge_names_in_core() -> list[str]:
    """Every name the core package holds or lists that belongs to the merge step."""
    found = set(core.__all__) & set(merge.__all__)
    for name, value in vars(core).items():
        if _from_merge(value):
            found.add(name)
    return sorted(found)


def test_the_core_package_offers_no_merge_name() -> None:
    assert merge_names_in_core() == []


def test_the_core_package_imports_nothing_from_the_merge_step() -> None:
    tree = ast.parse(CORE_INIT.read_text())
    sources = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    assert not [s for s in sources if s.startswith(merge.__name__)]


def test_every_name_the_core_package_lists_exists() -> None:
    """A listed name nothing defines breaks a wildcard import and hides a stale tie."""
    assert [name for name in core.__all__ if not hasattr(core, name)] == []


def test_the_guard_catches_a_merge_name_put_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(core, "MergeService", merge.MergeService, raising=False)
    monkeypatch.setattr(core, "__all__", [*core.__all__, "review_summary"])
    assert merge_names_in_core() == ["MergeService", "review_summary"]
