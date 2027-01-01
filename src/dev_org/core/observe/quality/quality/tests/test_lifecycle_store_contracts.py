"""The task lifecycle, handover and node lease take only the record contracts they call (issue #3282)."""

from __future__ import annotations

import ast
import pathlib
import re

from dev_org.core.delivery.attempts import handover
from dev_org.core.observe.quality.quality.history import STORE_NAMES
from dev_org.core.run.machines import node_lease
from dev_org.model.board import lifecycle

#: The contract for every kind of record, and the two stores that keep them all.
WHOLE_STORE = re.compile(r"\b(?:Store|InMemoryStore|PostgresStore)\b")
MODULES = (lifecycle, handover, node_lease)


def _imported_names(source: str) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            module = node.module.removeprefix("dev_org.")
            names.update(f"{module}.{alias.name}" for alias in node.names)
    return names


def test_the_task_lifecycle_names_only_the_record_contracts_it_uses() -> None:
    sources = {m.__name__: pathlib.Path(str(m.__file__)).read_text(encoding="utf-8") for m in MODULES}
    # The quality view's whole_store measure would list a module importing the whole contract.
    assert [name for name, src in sources.items() if _imported_names(src) & STORE_NAMES] == []
    assert [name for name, src in sources.items() if WHOLE_STORE.search(src)] == []
    # Each one names a small contract from the store instead.
    assert all("dev_org.foundation.state.store import" in src for src in sources.values())
