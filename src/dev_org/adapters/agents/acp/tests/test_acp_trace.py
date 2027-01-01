"""The engine adapter's trace lines, written by the functions of its own module."""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.agents.acp import trace
from dev_org.adapters.agents.acp.adapter import AcpAdapter
from dev_org.foundation.state.models import Task

if TYPE_CHECKING:
    import pytest

_NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


class _FixedClock(datetime):
    @classmethod
    def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
        del tz
        return _NOW


def _task() -> Task:
    return Task(id="t-1", organization_id="org", project_id="proj", title="Lift the trace")


def _expected(source: str, event_type: str, payload: dict[str, object]) -> str:
    record = {
        "schema": "dev-org.event.v1",
        "event_type": event_type,
        "task_id": "t-1",
        "title": "Lift the trace",
        "organization_id": "org",
        "project_id": "proj",
        "source": source,
        "occurred_at": _NOW.isoformat(),
        "payload": payload,
        "attempt_id": "a-1",
    }
    return json.dumps(record) + "\n"


def test_a_commit_and_a_session_write_the_same_trace_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(trace, "datetime", _FixedClock)
    monkeypatch.setattr(trace, "_commit_subject", lambda _workspace, _sha: "feat: Do it")
    path = tmp_path / "trace.jsonl"
    adapter = AcpAdapter(command="claude-agent-acp", trace_path=path)
    adapter.__dict__["_current_attempt_id"] = "a-1"

    adapter._record_session(_task(), str(tmp_path), session_id="s-9")  # noqa: SLF001 - the adapter's own call
    adapter._record_commit(_task(), str(tmp_path), commit_sha="c0ffee")  # noqa: SLF001
    adapter._record_progress(_task(), str(tmp_path), " M src/x.py")  # noqa: SLF001

    assert path.read_text(encoding="utf-8") == (
        _expected(
            adapter.engine_name,
            "session.started",
            {"session_started": True, "agent_reported": True, "engine_session_id": "s-9"},
        )
        + _expected(
            adapter.engine_name,
            "task.progress",
            {"commit": "c0ffee", "commit_subject": "feat: Do it", "agent_reported": True},
        )
        + _expected(
            adapter.engine_name,
            "task.progress",
            {"files_changed": 1, "files": ["src/x.py"], "agent_reported": True},
        )
    )
    assert len(adapter._progress["t-1"]) == 3  # noqa: SLF001


def test_a_commit_without_a_subject_is_labelled_by_its_short_sha(tmp_path: Path) -> None:
    records: list[dict[str, object]] = []
    target = trace.TraceTarget("claude", event_sink=records.append)
    snapshots: trace.Snapshots = []

    trace.record_commit(target, snapshots, _task(), str(tmp_path), "0123456789abcdef")

    assert records[0]["payload"] == {
        "commit": "0123456789abcdef",
        "commit_subject": "0123456789ab",
        "agent_reported": True,
    }
    assert "attempt_id" not in records[0]


def test_a_failing_sink_never_fails_the_delivery(tmp_path: Path) -> None:
    def broken(_record: dict[str, object]) -> None:
        raise RuntimeError

    target = trace.TraceTarget("claude", trace_path=tmp_path / "missing" / "trace.jsonl", event_sink=broken)

    trace.record_event(target, {"event_type": "task.progress"})


def test_the_trace_module_does_not_import_the_adapter() -> None:
    tree = ast.parse(Path(str(trace.__file__)).read_text(encoding="utf-8"))
    imported = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)] + [
        alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names
    ]
    assert not [name for name in imported if "adapter" in name]
