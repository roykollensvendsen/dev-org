"""The journal sinks take only the record contracts they use (epic #2917).

``dev_org.foundation.state.store.Store`` is the contract for every kind of stored record
(tasks, attempts, events, sessions and the rest). The sinks turn loop, delivery
and merge events into journal records, and they write only events, with the
issues and attempts those events are attributed to. Each part that touches a
store keeps to the small contract (``TaskStore``, ``AttemptStore``,
``EventStore``) for exactly the records it uses, never the whole ``Store`` or a
concrete store that keeps them all. These tests pin that so the daily measure's
``whole_store`` count for the sinks stays at zero, and that nothing stored
changes when the narrower contract is handed in.
"""

from __future__ import annotations

import ast
import pathlib
import re
from typing import TYPE_CHECKING, Any, get_protocol_members

from dev_org.foundation.state.store import AttemptStore, EventStore, InMemoryStore, TaskStore
from dev_org.foundation.state.tests.test_architecture_store import new_holders
from dev_org.foundation.state.tests.test_architecture_store_contracts import SRC
from dev_org.service.journal.sinks import record_builders, records

if TYPE_CHECKING:
    from types import ModuleType

FOLDER = SRC / "service" / "journal" / "sinks"
#: The whole record contract; a concrete store that keeps every kind (issue #3039) is not counted.
WHOLE_STORE = re.compile(r"\bStore\b")
#: The per-record contracts a sink may take (epic #2917: never a whole store).
_RECORD_CONTRACTS = ("TaskStore", "AttemptStore", "EventStore")
#: The trace writer a sink may also take; it appends a record to the trace, not a store.
_TRACE_APPEND = "append_record"


def _whole_store_lines(folder: pathlib.Path) -> dict[str, list[int]]:
    """Each file of the folder with the lines naming the whole record contract.

    The folder's own ``tests/`` is left out: the tests name ``Store`` to guard against it.
    """
    found: dict[str, list[int]] = {}
    for path in sorted(folder.rglob("*.py")):
        if "tests" in path.relative_to(folder).parts:
            continue
        hits = [
            number
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
            if WHOLE_STORE.search(line)
        ]
        if hits:
            found[path.relative_to(folder).as_posix()] = hits
    return found


def _source(module: ModuleType) -> str:
    """The module's own source, read from its file (every bundled module has one)."""
    assert module.__file__ is not None
    return pathlib.Path(module.__file__).read_text(encoding="utf-8")


def _state_imports(module: ModuleType) -> list[set[str]]:
    """The names each record-contract import from the state layer in ``module`` carries."""
    tree = ast.parse(_source(module))
    return [
        {alias.name for alias in node.names}
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and (node.module or "")
        in (
            "dev_org.foundation.state",
            "dev_org.foundation.state.store",
            "dev_org.foundation.state.trace_file",
        )
    ]


def _store_operations(*contracts: type) -> set[str]:
    """Every operation the given contracts offer together."""
    return {name for contract in contracts for name in get_protocol_members(contract)}


def _only(kept: InMemoryStore, *contracts: type) -> Any:
    """A stand-in over ``kept`` with the operations of ``contracts`` and no others."""
    operations = {name: staticmethod(getattr(kept, name)) for name in _store_operations(*contracts)}
    return type("OnlyThese", (), operations)()


def test_no_sinks_file_names_the_whole_store() -> None:
    """None of the sinks' own parts asks for every kind of record at once (epic #2917)."""
    assert _whole_store_lines(FOLDER) == {}


def test_the_whole_store_measure_counts_no_sink_file() -> None:
    """The daily ``whole_store`` count for the sinks module stays empty (epic #2917)."""
    refused = [line for line in new_holders(SRC, allowed=()) if line.startswith("service/journal/sinks/")]
    assert refused == []


def test_a_new_whole_store_in_the_sinks_folder_is_found(tmp_path: pathlib.Path) -> None:
    """A made-up sink file that slips back to the whole contract is caught by the guard."""
    (tmp_path / "narrow.py").write_text(
        "from dev_org.foundation.state.store import TaskStore\n", encoding="utf-8"
    )
    (tmp_path / "wide.py").write_text(
        '"""Wide."""\n\nfrom dev_org.foundation.state.store import Store\n', encoding="utf-8"
    )
    assert _whole_store_lines(tmp_path) == {"wide.py": [3]}


#: The sinks' own files that take a record contract, each of which must stay off the whole one.
_NAMED_FILES = ("records.py", "record_builders.py", "loop_journal.py")
#: A type-only import of the whole contract, which the measure counts too.
_TYPED_WHOLE_STORE = "\nif TYPE_CHECKING:\n    from dev_org.foundation.state.store import Store\n"


def test_the_measure_refuses_a_type_only_whole_store_in_each_sink_file(tmp_path: pathlib.Path) -> None:
    """The real sink files pass the measure as they are, and each fails it with a type-only ``Store``."""
    copied = tmp_path / "dev_org"
    sinks = copied / "service" / "journal" / "sinks"
    sinks.mkdir(parents=True)
    for name in _NAMED_FILES:
        (sinks / name).write_text((FOLDER / name).read_text(encoding="utf-8"), encoding="utf-8")
    assert new_holders(copied, allowed=()) == []

    for name in _NAMED_FILES:
        path = sinks / name
        path.write_text(path.read_text(encoding="utf-8") + _TYPED_WHOLE_STORE, encoding="utf-8")
    refused = new_holders(copied, allowed=())
    assert [line.split(":")[0] for line in refused] == sorted(
        f"service/journal/sinks/{name}" for name in _NAMED_FILES
    )


def test_the_sinks_import_only_the_record_contracts_they_use() -> None:
    """No sink file imports the whole store; each takes only issue, attempt or event contracts."""
    for module in (records, record_builders):
        for names in _state_imports(module):
            stores = {name for name in names if name.endswith("Store")}
            assert stores <= set(_RECORD_CONTRACTS), (module.__name__, names)
            assert names <= set(_RECORD_CONTRACTS) | {_TRACE_APPEND}, (module.__name__, names)


def test_the_sinks_use_the_two_small_contracts_they_name() -> None:
    """The records module takes the three small contracts and the trace writer, each from its own module."""
    assert _state_imports(records) == [{"AttemptStore", "EventStore", "TaskStore"}, {_TRACE_APPEND}]


def test_the_durable_sink_needs_only_the_three_record_contracts() -> None:
    """``EventRecordStore`` offers exactly the issue, attempt and event contracts."""
    needed = _store_operations(TaskStore, AttemptStore, EventStore)
    assert get_protocol_members(records.EventRecordStore) == needed


def test_the_sink_writes_the_same_through_only_the_contracts_it_uses() -> None:
    """Nothing stored changes: a store narrowed to the contracts writes the same events.

    Appending an event through a store that offers only the issue, attempt and
    event operations, and through the whole in-memory store, saves the same
    task, attempt and event; a read that reaches for a reservation is refused.
    """
    whole, kept = InMemoryStore(), InMemoryStore()
    fewer = _only(kept, TaskStore, AttemptStore, EventStore)
    assert not hasattr(fewer, "save_reservation")

    record: dict[str, object] = {
        "event_type": "attempt.preserved",
        "task_id": "t-GH-9",
        "attempt_id": "a-9",
        "title": "Nine",
        "organization_id": "org",
        "project_id": "proj",
        "occurred_at": "2026-12-26T10:00:00+00:00",
        "payload": {"branch": "t-GH-9"},
    }
    records.event_store_sink(fewer)(record)
    records.event_store_sink(whole)(record)

    assert kept.get_task("t-GH-9").title == "Nine"  # type: ignore[union-attr]
    assert kept.get_attempt("a-9").task_id == "t-GH-9"  # type: ignore[union-attr]
    assert kept.all_events() == whole.all_events()
