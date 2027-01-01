"""The delivery runner and the workspace housekeeping hold no stored records (issue #3268).

Epic #2917 narrows the contract for every kind of stored record, ``Store``, to
small contracts for only the records each part uses. The delivery runner and
the workspace housekeeping turned out to use none: they are handed the task and
the attempt they work on, and read no record from the store themselves. These
tests pin that, so a change to an unrelated kind of record never reaches them.
"""

from __future__ import annotations

import pathlib
import re

from dev_org.core.delivery.steps import delivery
from dev_org.core.delivery.workspace import workspace
from dev_org.foundation.state.tests.test_architecture_store_contracts import (
    NARROWED_ENTRIES,
    SRC,
    STORE_FILES,
    _holders,
)

FOLDERS = {
    "core/delivery/steps/delivery": pathlib.Path(delivery.__file__).parent,
    "core/delivery/workspace/workspace": pathlib.Path(workspace.__file__).parent,
}
#: The shared test folder at the root of the repository, which holds the delivery tests.
TESTS = SRC.parents[1] / "tests"
#: The contract for every kind of record, and the two stores that keep them all.
WHOLE_STORE = re.compile(r"\b(?:Store|InMemoryStore|PostgresStore)\b")
STORE_MODULE = "dev_org.foundation.state.store"


def _sources() -> dict[str, str]:
    """Every Python file of the two folders (their own tests left out), by its path under ``src/dev_org``."""
    found: dict[str, str] = {}
    for name, folder in FOLDERS.items():
        for path in sorted(folder.rglob("*.py")):
            if "tests" in path.relative_to(folder).parts:
                continue  # the folder's own tests are checked on their own below
            found[f"{name}/{path.relative_to(folder).as_posix()}"] = path.read_text(encoding="utf-8")
    return found


def test_delivery_and_workspace_take_no_store_contract() -> None:
    sources = _sources()
    assert "core/delivery/steps/delivery/__init__.py" in sources
    assert "core/delivery/workspace/workspace/__init__.py" in sources
    # Neither the whole contract nor any small one: they read no record themselves.
    assert [name for name, source in sources.items() if WHOLE_STORE.search(source)] == []
    assert [name for name, source in sources.items() if STORE_MODULE in source] == []


def test_the_delivery_tests_run_without_the_whole_store() -> None:
    source = (TESTS / "test_delivery_entry.py").read_text(encoding="utf-8")
    assert "dev_org.core.delivery.steps.delivery" in source
    assert not WHOLE_STORE.search(source)


def test_the_guard_names_neither_folder_as_a_holder() -> None:
    excused = (*STORE_FILES, *NARROWED_ENTRIES)
    assert [name for name in excused if name.startswith(tuple(FOLDERS))] == []
    assert [name for name in _holders(SRC) if name.startswith(tuple(FOLDERS))] == []
