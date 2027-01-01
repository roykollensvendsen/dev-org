"""Each line of the trace file names its record shape (issue #5777, LOG-R22).

Every part of dev-org that writes the trace is asked for one event, and each
line must name ``dev-org.event.v1``. A line written before that is read as the
same shape, and the event store's row for the same event names it too.
"""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.acp import trace as engine_trace
from dev_org.adapters.agents.credential_guard import RefusalCounter
from dev_org.adapters.gateway.board_read import kept_copy
from dev_org.entries.commands.backup import _report_failure
from dev_org.entries.commands.merge import _merge_event_sink
from dev_org.foundation.state import forms, trace_file
from dev_org.foundation.state.models import Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.state.trace_records.trace import load_trace
from dev_org.model.contracts.delivery_error import DeliveryRefusedError
from dev_org.service import settings
from dev_org.service.board.stored_board_wiring import _journal
from dev_org.service.journal.sinks import loop_journal, records
from dev_org.service.loop import loop_events, service, tmux_view
from dev_org.service.loop.loop_control import restart
from dev_org.service.loop.loop_wiring import escalation, merge_pass

if TYPE_CHECKING:
    from collections.abc import Callable

ROOT = pathlib.Path(__file__).resolve().parent.parent
V1 = "dev-org.event.v1"

_RECORD: dict[str, object] = {
    "event_type": "task.progress",
    "task_id": "t-1",
    "attempt_id": "a-1",
    "source": "acp",
    "occurred_at": "2026-12-29T10:00:00+00:00",
    "payload": {"note": "one"},
}


@pytest.fixture
def trace(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """The trace every writer finds in a config folder of the test's own."""
    monkeypatch.setenv(forms.CONFIG_DIR_ENV, str(tmp_path))
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    return tmp_path / "follow.jsonl"


def _lines(trace: pathlib.Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]


def _ignore(_record: dict[str, object]) -> None:
    """A durable store that keeps nothing."""


def _engine_session(trace: pathlib.Path) -> None:
    target = engine_trace.TraceTarget(source="opencode", trace_path=trace)
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="one")
    engine_trace.record_session(target, [], task, "/nowhere")


def _refused_credential(trace: pathlib.Path) -> None:
    RefusalCounter(lambda _name, _call: True, trace_path=trace).decide("Bash", {"command": "cat key"})


def _cut_trace(trace: pathlib.Path) -> None:
    trace_file.append_record(trace, dict(_RECORD))
    copy = trace_file.back_up(trace)
    trace.write_text("", encoding="utf-8")
    trace_file.merge_back(copy, trace)


def _night_watch(script: str, call: str) -> Callable[[pathlib.Path], None]:
    """Run one journal function of the night watch's shell scripts against the trace."""

    def write(trace: pathlib.Path) -> None:
        shell = f'BACKUP_TRACE="{trace}"\nLOOP_EVENTS="{trace}"\n. "{ROOT}/scripts/{script}"\n{call}\n'
        subprocess.run(["bash", "-c", shell], capture_output=True, timeout=30, check=True)

    return write


#: The event each writer leaves on the trace, and how to make it write one.
WRITERS: dict[str, Callable[[pathlib.Path], object]] = {
    "loop.idle": lambda _t: loop_events.loop_event_sink(_ignore)("loop.idle", {"reason": "none"}),
    "task.progress": lambda t: records.delivery_event_sink(_ignore, t)(dict(_RECORD)),
    "loop.failed": lambda _t: loop_journal.journal_loop_failed(DeliveryRefusedError("no", "why", "next")),
    "delivery.ended": lambda _t: loop_journal.journal_trace_record(
        _RECORD | {"event_type": "delivery.ended"}
    ),
    "session.started": lambda _t: tmux_view.record_session_start({"task_id": "t-1"}, _ignore),
    "session.started by the engine": _engine_session,
    "task.progress of a refusal": _refused_credential,
    "pr.merged": lambda _t: merge_pass.merge_event_sink()("pr.merged", {"pr": 1}),
    "pr.merged by hand": lambda _t: _merge_event_sink()("pr.merged", {"pr": 1}),
    "escalation.started": lambda _t: escalation.escalation_start_session("mend it"),
    "restart.stop": lambda _t: restart.journal_restart_step("stop", "drained"),
    "pin.moved": lambda _t: settings.journal_pin_event("pin.moved", {"to": "abc"}),
    "store.backup_failed": lambda _t: _report_failure(OSError("disk full")),
    "board.read_from_copy": lambda _t: kept_copy.journal_read_from_copy(1.0),
    "board.read_from_store": lambda _t: _journal("board.read_from_store", {}),
    "trace.shrank": _cut_trace,
    "store.backup_missed": _night_watch("night-watch-backup.sh", '_journal_backup_missed "no date"'),
    "loop.linger": _night_watch("night-watch-linger.sh", "journal_loop_linger 1 600"),
}


def test_every_line_the_writer_offers_names_its_schema(trace: pathlib.Path) -> None:
    """One event from each writer: the kind it is named for lands last, and every line names v1."""
    for kind, write in WRITERS.items():
        write(trace)
        lines = _lines(trace)
        assert lines[-1]["event_type"] == kind.split()[0], kind
        assert {line.get("schema") for line in lines} == {V1}, kind
        trace.unlink()


def test_no_code_appends_to_the_trace_past_its_one_writer() -> None:
    """A new writer that opens the trace itself would leave its lines without a schema."""
    own_append = re.compile(r"trace\w*(\(\))?\.open\(\s*[\"']a")
    found = [
        str(path.relative_to(ROOT))
        for path in sorted((ROOT / "src" / "dev_org").rglob("*.py"))
        if "tests" not in path.parts and own_append.search(path.read_text(encoding="utf-8"))
    ]
    assert found == ["src/dev_org/foundation/state/trace_file.py"]


def test_the_writer_leaves_the_callers_record_alone(trace: pathlib.Path) -> None:
    record = dict(_RECORD)
    trace_file.append_record(trace, record)
    assert "schema" not in record


def test_a_line_from_before_the_schema_field_reads_as_v1(trace: pathlib.Path) -> None:
    """The loader the views use reads an old line, which names no schema, as v1."""
    assert "schema" not in _RECORD
    trace.write_text(json.dumps(_RECORD) + "\n", encoding="utf-8")
    store = InMemoryStore()
    assert load_trace(trace, store) == 1
    (event,) = store.events_for_task("t-1")
    assert (event.schema_version, event.payload) == (V1, {"note": "one"})


def test_the_store_row_and_the_trace_line_name_the_same_schema(trace: pathlib.Path) -> None:
    """The delivery's own sink writes one event to both places, and both name one schema."""
    store = InMemoryStore()
    records.delivery_event_sink(records.event_store_sink(store), trace)(dict(_RECORD))
    (line,) = _lines(trace)
    (row,) = store.events_for_task("t-1")
    assert row.schema_version == line["schema"] == V1
