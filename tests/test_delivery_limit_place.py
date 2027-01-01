"""The ready pull request guard reads the delivery limit without the merge step (issue #3409).

The guard imported the merge step for one number, ``DELIVERY_LIMIT``, which
made a steady module lean on a much less steady one. The number now lives in
``core/sent_back.py``, which the guard and the merge step both read.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import timedelta

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.merge.drafts import ready_pr_guard
from dev_org.core.merge.steps.merge import conflict_give_up
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.model.results import sent_back

ROOT = pathlib.Path(__file__).parent.parent
PACKAGE = ROOT / "src" / "dev_org"
GUARD = PACKAGE / "core" / "merge" / "drafts" / "ready_pr_guard.py"
MERGE = "dev_org.core.merge.steps.merge"


def _imported(path: pathlib.Path) -> set[str]:
    """Every module the file names in an import, type-checking imports included."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def _is_merge(name: str) -> bool:
    return name == MERGE or name.startswith(MERGE + ".")


def test_the_guard_does_not_import_the_merge_step() -> None:
    found = sorted(name for name in _imported(GUARD) if _is_merge(name))
    assert found == []


def test_the_guard_and_the_merge_step_share_one_limit() -> None:
    assert vars(ready_pr_guard)["DELIVERY_LIMIT"] is sent_back.DELIVERY_LIMIT
    assert vars(conflict_give_up)["DELIVERY_LIMIT"] is sent_back.DELIVERY_LIMIT
    assert timedelta(minutes=30) == sent_back.DELIVERY_LIMIT


def test_the_guard_has_no_stability_break_to_the_merge_step() -> None:
    doc = quality.measure(PACKAGE, adapter=PythonAdapter())
    breaks = [
        e
        for e in doc["sdp"]
        if e["from"] == "core.merge.drafts.ready_pr_guard" and _is_merge(f"dev_org.{e['to']}")
    ]
    assert breaks == []
