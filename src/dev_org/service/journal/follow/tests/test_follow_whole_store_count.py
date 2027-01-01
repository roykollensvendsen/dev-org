"""The system-wide whole-store count stays at zero, with no follow file in it (issue #5037).

The whole-store measure lists every file outside the store that takes the
record store's whole contract. Follow left that list earlier, and with it the
system count reached zero; this test pins both.
"""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.adapters.agents import quality_python
from dev_org.core.observe.quality.quality import history as quality_history

ROOT = Path(quality_history.__file__).parents[2]


def _facts(folder: Path) -> list:
    """The measured facts of every Python file under one folder."""
    files = sorted(f for f in folder.rglob("*.py") if "tests" not in f.relative_to(folder).parts)
    return [quality_python.facts(ast.parse(f.read_text()), f.relative_to(ROOT), "dev_org", 1) for f in files]


def test_the_system_whole_store_count_is_zero_and_names_no_follow_file() -> None:
    """No source file takes the whole store, so no follow file can be counted."""
    listed = quality_history.whole_store(_facts(ROOT))
    assert listed == []
