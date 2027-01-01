"""Loop event sink: writes the same task id as the runner (no duplicate rows).

The BoardLoop's audit sink appends to the same trace the engine writes, but
it used the bare issue number ("94") while the runner builds "t-GH-94" — so
one delivery became two work-view rows. The sink must build the same id.
"""

from __future__ import annotations

import ast
import json
import pathlib
import tomllib
from typing import TYPE_CHECKING, get_protocol_members

from dev_org import cli
from dev_org.core.observe.quality import quality_door as quality
from dev_org.entries.commands import tests_owners
from dev_org.foundation.state.store import AttemptStore, EventStore, InMemoryStore, TaskStore
from dev_org.service import settings
from dev_org.service.journal import quality_reading
from dev_org.service.journal.sinks import records as sink_records
from dev_org.service.loop.loop_events import loop_event_sink as _loop_event_sink
from dev_org.service.loop.loop_wiring import merge_pass as _loop_merge_pass
from dev_org.service.loop.service import read_trace_records

if TYPE_CHECKING:
    import pytest


def _no_durable_store(_record: dict[str, object]) -> None:
    """A durable writer that keeps nothing, so a test never reaches the operator's hub store."""


def _only_record_contracts(kept: InMemoryStore) -> object:
    """A stand-in over ``kept`` offering the issue, attempt and event stores, nothing else."""
    contracts = (TaskStore, AttemptStore, EventStore)
    names = {name for contract in contracts for name in get_protocol_members(contract)}
    operations = {name: staticmethod(getattr(kept, name)) for name in names}
    return type("OnlyRecordContracts", (), operations)()


def test_the_durable_sink_needs_only_the_issue_attempt_and_event_stores() -> None:
    """The durable sink saves the issue, the attempt and the event through the small contracts alone."""
    kept = InMemoryStore()
    sink = sink_records.event_store_sink(_only_record_contracts(kept))  # type: ignore[arg-type]

    sink({"event_type": "task.started", "task_id": "t-GH-7", "attempt_id": "a-1", "title": "Seven"})

    assert kept.get_task("t-GH-7").title == "Seven"  # type: ignore[union-attr]
    assert kept.get_attempt("a-1").task_id == "t-GH-7"  # type: ignore[union-attr]
    assert [event.event_type for event in kept.events_for_attempt("a-1")] == ["task.started"]
    assert get_protocol_members(sink_records.EventRecordStore) == {
        name for contract in (TaskStore, AttemptStore, EventStore) for name in get_protocol_members(contract)
    }


def test_the_durable_sink_stores_the_event_the_trace_record_makes() -> None:
    """Through the small contracts the stored event is the one a full store gets, field for field."""
    kept, full = InMemoryStore(), InMemoryStore()
    sink = sink_records.event_store_sink(_only_record_contracts(kept))  # type: ignore[arg-type]
    record: dict[str, object] = {
        "event_type": "attempt.preserved",
        "task_id": "t-GH-8",
        "attempt_id": "a-8",
        "source": "runner",
        "occurred_at": "2026-12-25T10:00:00+00:00",
        "payload": {"branch": "t-GH-8"},
    }

    sink(record)
    sink_records.event_store_sink(full)(record)

    assert kept.all_events() == full.all_events()
    assert [event.payload for event in kept.all_events()] == [{"branch": "t-GH-8"}]


def test_sinks_take_no_whole_store() -> None:
    """The sinks take no ``Store``, by import, annotation or attribute (issue #4198, issue #5237)."""
    files = sorted(pathlib.Path(str(sink_records.__file__)).parent.glob("*.py"))
    assert "records.py" in {path.name for path in files}
    for path in files:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                assert "Store" not in [alias.name for alias in node.names], path.name
            assert "Store" not in (getattr(node, "id", None), getattr(node, "attr", None)), path.name


def _state_package_imports(path: pathlib.Path) -> list[str]:
    """The names a file takes straight from the ``dev_org.foundation.state`` package, not one of its modules."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "dev_org.foundation.state":
            names += [alias.name for alias in node.names]
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names if alias.name == "dev_org.foundation.state"]
    return names


def test_no_file_of_the_sinks_imports_the_whole_state_package() -> None:
    """Each sink names the one state module it reads, never the package as a whole (issue #5173)."""
    files = sorted(pathlib.Path(str(sink_records.__file__)).parent.glob("*.py"))
    assert {"records.py", "log_place.py"} <= {path.name for path in files}
    for path in files:
        assert _state_package_imports(path) == [], path.name


def test_the_sinks_module_lists_only_the_state_modules_it_writes() -> None:
    """The sinks' declared uses name each state module they read, never the package (issue #5585)."""
    folder = pathlib.Path(str(sink_records.__file__)).parent
    uses = tomllib.loads((folder / "module.toml").read_text(encoding="utf-8"))["module"]["uses"]
    state = sorted(name for name in uses if name.startswith("dev_org.foundation.state"))
    assert state == [
        "dev_org.foundation.state.forms",
        "dev_org.foundation.state.models",
        "dev_org.foundation.state.store",
        "dev_org.foundation.state.trace_event",
        "dev_org.foundation.state.trace_file",
    ]


def test_the_quality_measure_counts_no_sink_as_taking_the_whole_store() -> None:
    """``dev-org quality`` reads the sinks as the system does and lists none of them (issue #4198)."""
    root = pathlib.Path(str(sink_records.__file__)).parents[3]
    adapter = quality_reading.adapter_for(root.parents[1])
    sinks = [path for path in adapter.files(root) if path.parent.name == "sinks"]
    assert sinks, "the reader found no file of the sinks"
    assert quality.whole_store([adapter.read(root, path) for path in sinks]) == []


def test_merge_pass_and_escalation_take_only_small_contracts() -> None:
    """The loop's merge pass and escalation take no whole ``Store`` (epic #2917).

    The merge pass reads the lock records and the escalation reads its own
    escalation state; neither holds the contract for every kind of record, so
    a change to an unrelated kind cannot reach them. The source is narrowed by
    the epic's slices; this test keeps a slip back to the whole ``Store`` from
    landing (the same guard the sinks folder has for issue #4198).
    """
    wiring = pathlib.Path(str(_loop_merge_pass.__file__)).parent
    files = [wiring / "merge_pass.py", wiring / "escalation.py"]
    for path in files:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                assert "Store" not in [alias.name for alias in node.names], path.name
            assert "Store" not in (getattr(node, "id", None), getattr(node, "attr", None)), path.name


def test_the_quality_measure_counts_no_loop_wiring_holder() -> None:
    """The quality measure lists neither the merge pass nor the escalation as a holder (epic #2917)."""
    wiring = pathlib.Path(str(_loop_merge_pass.__file__)).parent
    root = wiring.parents[2]  # the measure knows an import only when it reads from the package's own folder
    adapter = quality_reading.adapter_for(root.parents[1])
    facts = [adapter.read(root, wiring / name) for name in ("escalation.py", "merge_pass.py")]
    assert [fact.path for fact in facts] == [
        "service/loop/loop_wiring/escalation.py",
        "service/loop/loop_wiring/merge_pass.py",
    ]
    assert all(fact.imports for fact in facts), "the measure saw no import, so it could find no holder"
    assert quality.whole_store(facts) == []


def test_the_loop_sink_writes_the_runners_task_id(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sink's task id matches the delivery runner's (t-GH-<number>)."""
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)  # the loop sink reads the settings folder
    trace = tmp_path / "follow.jsonl"

    sink = _loop_event_sink(_no_durable_store)
    sink("loop.picked", {"external_id": "94", "title": "Tool registry"})

    record = json.loads(trace.read_text(encoding="utf-8").splitlines()[0])
    assert record["task_id"] == "t-GH-94"  # the runner's own id, not "94"


def test_a_sink_event_without_an_external_id_is_harmless(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A payload with no external id writes an empty task id, not a crash."""
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)  # the loop sink reads the settings folder
    trace = tmp_path / "follow.jsonl"

    sink = _loop_event_sink(_no_durable_store)
    sink("loop.no_eligible", {"open": []})

    record = json.loads(trace.read_text(encoding="utf-8").splitlines()[0])
    assert record["task_id"] == ""
    assert record["event_type"] == "loop.no_eligible"


def test_the_trace_reader_skips_a_torn_final_line(tmp_path: pathlib.Path) -> None:
    """A kill mid-append must not stop the loop: a torn line is skipped.

    Regression for the 2026-12-05 night, when a loop killed mid-write left
    a torn JSON line at the trace tail; the reader's tolerance is the
    property LOG-R24 pins (the writer's atomic append is its other half).
    """
    trace = tmp_path / "follow.jsonl"
    trace.write_text(
        '{"event_type": "loop.picked", "task_id": "t-GH-1"}\n'
        '{"event_type": "task.progress", "task_id": "t-GH-1", "occurred_at": "2026-12-05T09:0'
    )

    records = read_trace_records(trace)

    assert [record["event_type"] for record in records] == ["loop.picked"]


SINKS = pathlib.Path(__file__).resolve().parents[1]


def test_the_test_owners_list_no_sinks_test_in_the_shared_folder() -> None:
    """``dev-org tests owners`` no longer finds this file among the shared tests (issue #6011)."""
    listed = {entry["path"] for entry in tests_owners.report(SINKS.parents[2])["files"]}

    assert "tests/test_loop_sink.py" not in listed
    assert pathlib.Path(__file__).resolve() == SINKS / "tests" / "test_loop_sink.py"


def test_the_guide_says_where_the_tests_are_and_how_to_run_only_them() -> None:
    """The sinks' guide names this file and the command that runs the sinks' tests alone (issue #6011)."""
    guide = (SINKS / "AGENTS.md").read_text(encoding="utf-8")

    assert "- `tests/test_loop_sink.py`: the sinks' own tests;" in guide
    assert "`uv run pytest src/dev_org/service/journal/sinks` runs only them" in guide
