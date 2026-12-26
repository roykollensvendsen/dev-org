"""The follow command takes only the record contracts it uses (epic #2917).

``dev_org.state.store.Store`` is the contract for every kind of stored record
(tasks, attempts, events, sessions and the rest). Follow reads only what a
delivery did: issues and their attempts from the recovery trace, and events
from the durable log. Each part that touches a store keeps to the small
contract (``TaskStore``, ``AttemptStore``, ``EventStore``) for exactly the
records it uses, never the whole ``Store`` or a concrete store that keeps
them all. These tests pin that so the daily measure's ``whole_store`` count
for follow stays at zero, and that nothing stored changes when the narrower
contract is handed in.
"""

from __future__ import annotations

import ast
import json
import pathlib
import re
from typing import TYPE_CHECKING, Any, get_protocol_members

from tests.test_architecture_store import new_holders
from tests.test_architecture_store_contracts import SRC

from dev_org.follow import needs, recovery, trace, watch
from dev_org.state.models import Event
from dev_org.state.store import AttemptStore, EventStore, InMemoryStore, TaskStore

if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import ModuleType

    from dev_org.state.models import Attempt, Task

FOLDER = SRC / "follow"
#: The whole record contract; a concrete store that keeps every kind (issue #3039) is not counted.
WHOLE_STORE = re.compile(r"\bStore\b")
#: The per-record contracts a follow store read may take (epic #2917: never a whole store).
_RECORD_CONTRACTS = ("TaskStore", "AttemptStore", "EventStore")


def _whole_store_lines(folder: pathlib.Path) -> dict[str, list[int]]:
    """Each file of the folder with the lines naming the whole record contract."""
    found: dict[str, list[int]] = {}
    for path in sorted(folder.rglob("*.py")):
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


def _store_imports(module: ModuleType) -> list[set[str]]:
    """The per-contract names each ``state.store`` import in ``module`` carries."""
    tree = ast.parse(_source(module))
    return [
        {alias.name for alias in node.names}
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("state.store")
    ]


def _source_names(module: ModuleType) -> set[str]:
    """Every name a module's source imports, reads or reaches through a module."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(_source(module))):
        if isinstance(node, ast.alias):
            names.add(node.name)
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    return names


def _store_operations(*contracts: type) -> set[str]:
    """Every operation the given contracts offer together."""
    return {name for contract in contracts for name in get_protocol_members(contract)}


def _only(kept: InMemoryStore, *contracts: type) -> Any:
    """A stand-in over ``kept`` with the operations of ``contracts`` and no others."""
    operations = {name: staticmethod(getattr(kept, name)) for name in _store_operations(*contracts)}
    return type("OnlyThese", (), operations)()


def _without_load_time(records: Sequence[Task | Attempt]) -> list[dict[str, object]]:
    """The records without the times that say when each was loaded, not what the trace says."""
    return [record.model_dump(exclude={"created_at", "updated_at", "started_at"}) for record in records]


def test_no_follow_file_names_the_whole_store() -> None:
    """None of follow's own parts asks for every kind of record at once (issue #4003)."""
    assert _whole_store_lines(FOLDER) == {}


def test_the_whole_store_measure_counts_no_follow_file() -> None:
    """The daily ``whole_store`` count for the follow module stays empty (issue #4003)."""
    refused = [line for line in new_holders(SRC, allowed=()) if line.startswith("follow/")]
    assert refused == []


def test_a_new_whole_store_in_the_follow_folder_is_found(tmp_path: pathlib.Path) -> None:
    """A made-up follow file that slips back to the whole contract is caught by the guard."""
    (tmp_path / "narrow.py").write_text("from dev_org.state.store import TaskStore\n", encoding="utf-8")
    (tmp_path / "wide.py").write_text(
        '"""Wide."""\n\nfrom dev_org.state.store import Store\n', encoding="utf-8"
    )
    assert _whole_store_lines(tmp_path) == {"wide.py": [3]}


#: The follow files issue #4452 names, each of which must stay off the whole contract.
_NAMED_FILES = ("watch.py", "steps.py", "trace.py", "needs.py")
#: A type-only import of the whole contract, which the measure counts too.
_TYPED_WHOLE_STORE = "\nif TYPE_CHECKING:\n    from dev_org.state.store import Store\n"


def test_the_measure_refuses_a_type_only_whole_store_in_each_follow_file(tmp_path: pathlib.Path) -> None:
    """The real follow files pass the measure as they are, and each fails it with a type-only ``Store``."""
    copied = tmp_path / "dev_org"
    (copied / "follow").mkdir(parents=True)
    for name in _NAMED_FILES:
        (copied / "follow" / name).write_text((FOLDER / name).read_text(encoding="utf-8"), encoding="utf-8")
    assert new_holders(copied, allowed=()) == []

    for name in _NAMED_FILES:
        path = copied / "follow" / name
        path.write_text(path.read_text(encoding="utf-8") + _TYPED_WHOLE_STORE, encoding="utf-8")
    refused = new_holders(copied, allowed=())
    assert [line.split(":")[0] for line in refused] == sorted(f"follow/{name}" for name in _NAMED_FILES)


def _folder_store_imports(folder: pathlib.Path) -> dict[str, set[str]]:
    """Each file of the folder with every name it imports from the record store module."""
    found: dict[str, set[str]] = {}
    for path in sorted(folder.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {name for found_names in _imports_from_store(tree) for name in found_names}
        if names:
            found[path.relative_to(folder).as_posix()] = names
    return found


def _imports_from_store(tree: ast.Module) -> list[set[str]]:
    """The names each import from the record store module in one parsed file carries."""
    return [
        {alias.name for alias in node.names}
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("state.store")
    ]


def test_every_follow_file_imports_only_the_record_contracts() -> None:
    """Every file under follow, a new one too, takes only issue, attempt or event contracts (issue #4778)."""
    found = _folder_store_imports(FOLDER)
    assert found == {"trace.py": set(_RECORD_CONTRACTS), "watch.py": {"EventStore"}}


def test_a_new_follow_file_with_another_contract_is_found(tmp_path: pathlib.Path) -> None:
    """A made-up follow file taking a contract follow never reads is caught by the folder walk."""
    (tmp_path / "extra.py").write_text("from dev_org.state.store import SessionStore\n", encoding="utf-8")
    assert _folder_store_imports(tmp_path) == {"extra.py": {"SessionStore"}}


def test_the_needs_list_reads_no_store_contract_at_all() -> None:
    """The needs list works on rows it is handed, so it imports no record contract (issue #4742)."""
    assert _store_imports(needs) == []


def test_the_trace_asks_only_for_issues_attempts_and_events() -> None:
    """The trace's protocol is exactly those three contracts, and no store name appears."""
    assert not {"Store", "InMemoryStore"} & _source_names(trace)
    needed = _store_operations(TaskStore, AttemptStore, EventStore)
    assert get_protocol_members(trace.TraceRecords) == needed
    asked = {
        name: function.__annotations__["store"]
        for name, function in vars(trace).items()
        if "store" in getattr(function, "__annotations__", {})
    }
    assert asked == {
        "load_trace": "TraceRecords",
        "_ingest_trace_record": "TraceRecords",
        "_attempt_of_record": "AttemptStore",
        "_latest_attempt": "AttemptStore",
        "_close_attempts": "AttemptStore",
    }


def test_a_trace_loads_the_same_through_only_the_contracts_it_uses(tmp_path: pathlib.Path) -> None:
    """Nothing stored changes: a store narrowed to the contracts loads the trace as before.

    Loading the same trace through a store that offers only the issue, attempt
    and event operations, and through the whole in-memory store, writes the
    same tasks, attempts and events; a read that reaches for a reservation is
    refused.
    """
    path = tmp_path / "follow.jsonl"
    path.write_text(
        "\n".join(
            json.dumps(line)
            for line in (
                {
                    "event_type": "loop.picked",
                    "task_id": "t-1",
                    "title": "Fix the title",
                    "occurred_at": "2026-12-22T08:00:00+00:00",
                },
                {
                    "event_type": "task.progress",
                    "task_id": "t-1",
                    "attempt_id": "a-1",
                    "occurred_at": "2026-12-22T08:01:00+00:00",
                    "payload": {"step": "tests"},
                },
                {
                    "event_type": "delivery.ended",
                    "task_id": "t-1",
                    "attempt_id": "a-1",
                    "occurred_at": "2026-12-22T08:02:00+00:00",
                },
            )
        )
        + "\n",
        encoding="utf-8",
    )
    whole, kept = InMemoryStore(), InMemoryStore()
    fewer = _only(kept, TaskStore, AttemptStore, EventStore)
    assert not hasattr(fewer, "save_reservation")

    assert trace.load_trace(path, fewer) == trace.load_trace(path, whole) == 3

    assert [task.title for task in kept.all_tasks()] == ["Fix the title"]
    attempts = kept.attempts_for_task("t-1")
    assert {attempt.id: attempt.status for attempt in attempts} == {
        "a-t-1": "completed",
        "a-1": "completed",
    }
    assert [event.event_type for event in kept.all_events()] == [
        "loop.picked",
        "task.progress",
        "delivery.ended",
    ]
    assert _without_load_time(kept.all_tasks()) == _without_load_time(whole.all_tasks())
    assert _without_load_time(attempts) == _without_load_time(whole.attempts_for_task("t-1"))
    assert kept.all_events() == whole.all_events()


def test_the_recovery_store_offers_only_the_records_follow_reads() -> None:
    """The trace fallback's own store keeps only issues, attempts and events (epic #2917)."""
    store = recovery.RecoveryStore()
    for whole in (
        "save_reservation",
        "save_session",
        "save_wait_condition",
        "save_knowledge_record",
    ):
        assert not hasattr(store, whole)
    needed = {"get_task", "save_task", "all_tasks", "get_attempt", "save_attempt", "attempts_for_task"}
    needed |= {"append_event", "all_events", "events_for_task", "events_for_attempt"}
    assert needed <= set(vars(type(store)))


def test_the_follow_recovery_runs_on_only_the_record_contracts(tmp_path: pathlib.Path, capsys: Any) -> None:
    """The recovery fallback reads a trace through a store that offers only what it uses.

    ``_follow_recovery`` loads the trace and draws a work row through a stand-in
    that exposes only the issue, attempt and event operations, never a whole
    store, so following a delivery stays off every other kind of record.
    """
    path = tmp_path / "follow.jsonl"
    path.write_text(
        json.dumps(
            {
                "event_type": "loop.picked",
                "task_id": "t-1",
                "title": "Fix the follow",
                "occurred_at": "2026-12-22T08:00:00+00:00",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    fewer = _only(InMemoryStore(), TaskStore, AttemptStore, EventStore)
    assert not hasattr(fewer, "save_reservation")

    vars(watch)["_follow_recovery"](path, behind=True, store=fewer)
    assert "partial  t-1" in capsys.readouterr().out
    assert vars(watch)["_follow_recovery"](path, behind=True, store=fewer) == (False, None)


def test_the_durable_log_offers_only_events() -> None:
    """The durable log follow opens is handed over as its events alone (issue #3167)."""
    store = InMemoryStore()
    store.append_event(
        Event(
            id="e-1", event_type="loop.picked", organization_id="o", project_id="p", task_id="t-1", source="s"
        )
    )
    store.append_event(
        Event(
            id="e-2",
            event_type="task.progress",
            organization_id="o",
            project_id="p",
            task_id="t-1",
            source="s",
        )
    )
    events = _only(store, EventStore)
    assert [event.event_type for event in events.all_events()] == ["loop.picked", "task.progress"]
    # A caller that holds the event contract can reach no other kind of record.
    assert not hasattr(events, "save_task")
    assert not hasattr(events, "get_task")
