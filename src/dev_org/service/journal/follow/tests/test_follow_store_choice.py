"""The follow module reads records through small contracts; its caller picks the store (issue #3280).

Before, the follow view opened the hub's database store itself, so a change to
any kind of record could break following a delivery. Now the service that
joins dev-org's parts hands it a read-only database store, and the quality
count of files taking the whole store leaves follow out.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import history
from dev_org.foundation.state.pg.pg_store import PostgresStore
from dev_org.service.journal.follow import watch
from dev_org.service.loop import service

SRC = pathlib.Path(__file__).resolve().parents[6] / "src" / "dev_org"
FOLLOW = SRC / "service" / "journal" / "follow"
CONCRETE = {
    "dev_org.foundation.state.pg.pg_store",
    "dev_org.foundation.state.PostgresStore",
    "dev_org.foundation.state.pg.pg_store.PostgresStore",
}


def _imported(path: pathlib.Path) -> set[str]:
    """Every module, and every name taken from a module, that one file imports."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


class _NoConnection:
    """A connection that refuses every use: a read-only store must not touch it when built."""

    def __getattr__(self, name: str) -> object:
        msg = f"the read-only store used the connection: {name}"
        raise AssertionError(msg)


def test_follow_imports_no_database_store() -> None:
    held = {path.name: _imported(path) & CONCRETE for path in sorted(FOLLOW.glob("*.py"))}
    assert {name: found for name, found in held.items() if found} == {}


def test_the_service_hands_follow_a_read_only_database_store() -> None:
    # Importing the service, as the command line does, is what wires the store in.
    assert service.__name__ == "dev_org.service.loop.service"
    assert watch.EVENT_LOG is not None
    store = watch.EVENT_LOG(_NoConnection())  # type: ignore[arg-type]
    assert isinstance(store, PostgresStore)


def test_quality_whole_store_list_leaves_out_follow() -> None:
    adapter = PythonAdapter()
    facts = [adapter.read(SRC, path) for path in adapter.files(SRC)]
    listed = history.whole_store(facts)
    assert listed is not None
    assert [path for path in listed if path.startswith("follow/")] == []
