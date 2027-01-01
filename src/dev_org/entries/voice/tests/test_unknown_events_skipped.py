"""LOG-R33: every reader that builds a view skips an event it does not know.

A newer dev-org may write an event an older reader has never seen. ``status``,
``tmux``, the voice tools and ``follow`` must each go on as if it were not
there: never fail or stop on it, never draw state from it, and never drop a
known event that comes after it. Only the line view of ``dev-org log`` still
shows it, as ``unknown event`` (LOG-R3), so nothing is hidden. These tests
give each reader a made-up event among known ones (issue for LOG-R33).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

from dev_org import cli
from dev_org.core.board.issues.work_view import WorkView
from dev_org.core.observe.log.log import LogRecord
from dev_org.core.observe.log.log_door import FileLogStore
from dev_org.core.observe.views.views import issue_state, log_view
from dev_org.entries.commands import status as status_module
from dev_org.entries.voice.look.service import LOOK_TOOLS, LookService
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.state.trace_records import trace
from dev_org.service import settings

#: An event a newer dev-org writes that this reader does not know (LOG-R3).
UNKNOWN = "task.handover"
#: The moment every record of the story is read at.
READ_AT = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)


def _log_record(
    event_type: str,
    seq: int,
    *,
    issue: int | None = None,
    at: str = "2026-12-10T09:00:00Z",
    payload: dict[str, object] | None = None,
) -> LogRecord:
    """One record as a tolerant reader reads it (LOG-R22)."""
    return LogRecord.from_dict(
        {
            "schema": "dev-org.event.v1",
            "seq": seq,
            "event_id": f"ev-{seq:012d}",
            "event_type": event_type,
            "occurred_at": at,
            "recorded_at": at,
            "project": "example/shop",
            "issue": issue,
            "attempt": 1,
            "source": "dev-org",
            "claimed": [],
            "causation_id": None,
            "payload": payload or {},
            "ids": {},
            "word": "",
            "text": "",
            "details": [],
        }
    )


def _log_store_with_unknown(place: Path) -> list[LogRecord]:
    """A log store with known events, one unknown, then a known event after.

    The unknown record is written straight to the store file the way a newer
    writer would have appended it, because this reader's own writer refuses a
    name outside its catalogue (LOG-R3). Reading stays tolerant (LOG-R22).
    """
    records = [
        _log_record("delivery.picked", 1, issue=11, at="2026-12-10T09:00:00Z", payload={"title": "T"}),
        _log_record(UNKNOWN, 2, issue=11, at="2026-12-10T09:02:00Z", payload={"reason": "future"}),
        _log_record("work.committed", 3, issue=11, at="2026-12-10T09:03:00Z", payload={"subject": "s"}),
    ]
    with (place / "events.jsonl").open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(f"{record.to_json_line()}\n")
    return FileLogStore(place).read_all()


def _trace_record(
    event_type: str, *, task_id: str = "t-GH-11", at: str, payload: dict[str, object] | None = None
) -> dict[str, object]:
    """One follow trace line, shaped as the loop writes it."""
    return {"event_type": event_type, "task_id": task_id, "occurred_at": at, "payload": payload or {}}


def _trace_with_unknown(place: Path) -> Path:
    """A follow trace with known events, one unknown, then a known event after."""
    lines = [
        _trace_record("loop.picked", at="2026-12-10T09:00:00Z", payload={"title": "T", "priority": 1}),
        _trace_record(UNKNOWN, at="2026-12-10T09:02:00Z", payload={"reason": "future"}),
        _trace_record("delivery.finished", at="2026-12-10T09:05:00Z", payload={"outcome": "success"}),
    ]
    path = place / "follow.jsonl"
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Criterion 1 and 3: the log view and ``dev-org follow`` print the known
# events, show the unknown as ``unknown event``, and never drop what follows.
# ---------------------------------------------------------------------------


def test_the_log_view_shows_the_known_events_and_the_unknown_one(tmp_path: Path) -> None:
    """The log page prints every known event and names the unknown one (LOG-R3)."""
    records = _log_store_with_unknown(tmp_path)
    lines = log_view.render(records, log_view.LogView(project="example/shop", read_at=READ_AT))
    joined = "\n".join(lines)
    assert "picked" in joined
    assert "committed" in joined  # a known event after the unknown one is not dropped
    assert f"unknown event  {UNKNOWN}" in joined


def test_dev_org_follow_prints_the_known_events_and_no_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org follow`` (the old name of ``log``) reads the same log and no error."""
    _log_store_with_unknown(tmp_path)
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path))
    assert cli.main(["follow"]) == 0
    joined = capsys.readouterr().out
    assert "committed" in joined
    assert f"unknown event  {UNKNOWN}" in joined


def test_an_unknown_event_is_never_a_sign_of_life() -> None:
    """The state draws no sign of life from an event it does not know (LOG-R33)."""
    records = [
        _log_record("delivery.started", 1, issue=11, at="2026-12-10T08:00:00Z"),
        _log_record(UNKNOWN, 2, issue=11, at="2026-12-10T09:55:00Z"),  # recent, but unknown
    ]
    # Only the old, known start remains: the attempt is quiet, never running.
    assert issue_state.issue_state(records, read_at=READ_AT) == "quiet"


def test_the_follow_stream_keeps_a_known_event_after_the_unknown_one(tmp_path: Path) -> None:
    """The trace follow reader never drops what comes after the unknown event."""
    trace_path = _trace_with_unknown(tmp_path)
    store = InMemoryStore()
    trace.load_trace(trace_path, store)
    events = [event for task in store.all_tasks() for event in store.events_for_task(task.id)]
    assert "delivery.finished" in [event.event_type for event in events]  # the known event after


def test_the_tmux_reader_loads_a_trace_with_an_unknown_event(tmp_path: Path) -> None:
    """The tmux work view reads a trace holding an unknown event and no error."""
    trace_path = _trace_with_unknown(tmp_path)
    store = InMemoryStore()
    trace.load_trace(trace_path, store)
    assert WorkView(store=store).snapshot() is not None


# ---------------------------------------------------------------------------
# Criterion 1: ``dev-org status`` reads a trace with an unknown event and no error.
# ---------------------------------------------------------------------------


def test_status_reads_a_trace_with_an_unknown_event_and_no_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org status`` goes on when the trace holds an event it does not know."""
    _trace_with_unknown(tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(status_module, "_board", lambda _repo: [])
    monkeypatch.setattr(status_module, "_store", lambda: None)
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: None)
    monkeypatch.setattr(status_module, "_last_sign", lambda _store, _attempt: None)
    # The log is held down, so the view ends with exit 3 (CLI-R18), never a crash.
    assert cli.main(["status"]) == 3
    assert "RUNNING 0 of 2" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Criterion 2: the voice look answers the same with or without the unknown event.
# ---------------------------------------------------------------------------


_KNOWN_VOICE_EVENTS = [
    {"at": "2026-12-10T08:30:00Z", "issue": 11, "group": "done", "name": "pr.merged"},
    {"at": "2026-12-10T09:00:00Z", "issue": 12, "group": "opened", "name": "pr.opened"},
]
_MADE_UP_VOICE_EVENT = {"at": "2026-12-10T08:45:00Z", "issue": 11, "group": "handover", "name": UNKNOWN}


def _voice_answers(place: Path, events: list[dict[str, object]]) -> dict[str, object]:
    """Every look tool's answer, read from a records folder holding these events."""
    place.mkdir()
    (place / "clock.txt").write_text("2026-12-10T10:00:00Z\n", encoding="utf-8")
    (place / "log.json").write_text(json.dumps({"events": events}), encoding="utf-8")
    service = LookService(fixture_dir=place, last_asked=datetime(2026, 12, 10, 8, 0, tzinfo=UTC))
    return {tool: service.call(tool, {}) for tool in sorted(LOOK_TOOLS)}


def test_the_voice_look_gives_the_same_answer_with_or_without_the_unknown_event(tmp_path: Path) -> None:
    """Every voice look answer read from the log ignores an event it does not know."""
    with_unknown = [_KNOWN_VOICE_EVENTS[0], _MADE_UP_VOICE_EVENT, _KNOWN_VOICE_EVENTS[1]]
    assert _voice_answers(tmp_path / "with", with_unknown) == _voice_answers(
        tmp_path / "base", _KNOWN_VOICE_EVENTS
    )


# ---------------------------------------------------------------------------
# The trace reader never fabricates ``task.progress`` for a line with no type.
# ---------------------------------------------------------------------------


def test_a_trace_line_with_no_event_type_is_skipped_not_read_as_task_progress(tmp_path: Path) -> None:
    """A line a newer writer left without a type is never a ``task.progress`` (LOG-R3)."""
    path = tmp_path / "follow.jsonl"
    path.write_text(
        "\n".join(
            [
                json.dumps(_trace_record("loop.picked", at="2026-12-10T09:00:00Z")),
                json.dumps({"task_id": "t-GH-11", "occurred_at": "2026-12-10T09:02:00Z", "payload": {}}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    store = InMemoryStore()
    loaded = trace.load_trace(path, store)
    assert loaded == 1  # only the typed line was loaded
    events = [event for task in store.all_tasks() for event in store.events_for_task(task.id)]
    assert [event.event_type for event in events] == ["loop.picked"]
