"""Every view built from the records prints the same with an unknown event in them.

A newer dev-org may write a kind of event an older reader has never seen; the
log only grows by adding events (LOG-R22). ``dev-org status``, ``dev-org
follow``, the tmux view and the voice look tools must then print exactly what
they print without it, and exit 0 (LOG-R33, issue #5771). Each test reads the
same story twice, once with a made-up event between known ones, and compares.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.observe.log.log import LogRecord
from dev_org.entries.commands import status as status_module
from dev_org.entries.commands.status.render import overview_document, overview_lines
from dev_org.entries.voice.look.service import LOOK_TOOLS, LookService
from dev_org.entries.voice.say import build_say
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.service import settings

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: A kind of event a newer dev-org writes that this reader does not know.
UNKNOWN = "task.handover_planned"
#: The moment every view is read at: 2026-12-15, 14:00 UTC.
NOW = datetime(2026, 12, 15, 14, 0, tzinfo=UTC).astimezone()
MINUTE = timedelta(minutes=1)
#: The clock ``dev-org follow`` stamps on its header when it reads; two reads may fall a minute apart.
_READ_AT = re.compile(r", read \d{2}:\d{2}\b")


def _event(event_type: str, ago: timedelta, number: int, payload: dict[str, object] | None = None) -> Event:
    """One event of issue 2's attempt, ``ago`` before the view is read."""
    return Event(
        id=f"e-{event_type}-{number}",
        event_type=event_type,
        organization_id="roy",
        project_id="dev-org",
        task_id="t-GH-2",
        attempt_id="a-2",
        source="claude",
        occurred_at=NOW - ago,
        payload=payload or {},
    )


def _status_store(*, unknown: bool) -> InMemoryStore:
    """Issue 2 started, went quiet, and a newer writer then added an unknown event."""
    store = InMemoryStore()
    store.save_task(Task(id="t-GH-2", organization_id="roy", project_id="dev-org", title="2"))
    store.save_attempt(Attempt(id="a-2", task_id="t-GH-2", status="running", started_at=NOW - 20 * MINUTE))
    events = [
        _event("session.started", 20 * MINUTE, 1, {"lane": "lane-1", "model": "opus"}),
        _event("delivery.quiet", 12 * MINUTE, 2),
    ]
    if unknown:
        events.append(_event(UNKNOWN, MINUTE, 3, {"reason": "future"}))
    for event in events:
        store.append_event(event)
    return store


def _overview(monkeypatch: pytest.MonkeyPatch, *, unknown: bool) -> status_module.Overview:
    """The status overview, with issue 2 open on the board."""
    board = [BoardIssue(external_id="2", title="2", labels=frozenset({"ready"}))]
    store = _status_store(unknown=unknown)
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: board)
    monkeypatch.setattr(status_module, "_store", lambda: store)
    return status_module.read_overview([])


def test_status_prints_the_same_with_an_unknown_event(monkeypatch: pytest.MonkeyPatch) -> None:
    """``dev-org status`` draws no state from an event it does not know."""
    without = _overview(monkeypatch, unknown=False)
    with_unknown = _overview(monkeypatch, unknown=True)
    assert overview_lines(with_unknown) == overview_lines(without)
    assert overview_document(with_unknown) == overview_document(without)


def _ago(minutes: int) -> str:
    """A moment ``minutes`` before now, as the writers stamp it."""
    return (datetime.now(UTC) - minutes * MINUTE).isoformat().replace("+00:00", "Z")


def _write_trace(place: Path, *, unknown: bool) -> None:
    """A trace where issue 11 started 20 minutes ago, then a newer writer spoke."""
    lines: list[dict[str, object]] = [
        {"event_type": "loop.picked", "task_id": "t-GH-11", "occurred_at": _ago(20), "payload": {}},
        {"event_type": "session.started", "task_id": "t-GH-11", "occurred_at": _ago(20), "payload": {}},
    ]
    if unknown:
        lines.append({"event_type": UNKNOWN, "task_id": "t-GH-11", "occurred_at": _ago(1), "payload": {}})
    (place / "follow.jsonl").write_text("".join(f"{json.dumps(line)}\n" for line in lines), encoding="utf-8")


def _tmux_output(
    place: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *, unknown: bool
) -> str:
    """What ``dev-org tmux`` prints for the trace, after checking it exits 0."""
    place.mkdir()
    _write_trace(place, unknown=unknown)
    monkeypatch.setattr(settings, "CONFIG_DIR", place)
    monkeypatch.setenv("NO_COLOR", "1")
    assert cli.main(["tmux"]) == 0
    return capsys.readouterr().out


def test_the_tmux_view_prints_the_same_with_an_unknown_event(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org tmux`` never reads an unknown event as the delivery's activity."""
    without = _tmux_output(tmp_path / "base", monkeypatch, capsys, unknown=False)
    with_unknown = _tmux_output(tmp_path / "with", monkeypatch, capsys, unknown=True)
    assert "quiet" in without
    assert with_unknown == without


def _log_line(event_type: str, seq: int, minutes: int, payload: dict[str, object]) -> str:
    """One record of issue 11 in the log store, as a newer writer appends it."""
    at = _ago(minutes)
    record = LogRecord.from_dict(
        {
            "schema": "dev-org.event.v1",
            "seq": seq,
            "event_id": f"ev-{seq:012d}",
            "event_type": event_type,
            "occurred_at": at,
            "recorded_at": at,
            "project": "example/shop",
            "issue": 11,
            "attempt": 1,
            "source": "dev-org",
            "claimed": [],
            "causation_id": None,
            "payload": payload,
            "ids": {},
            "word": "",
            "text": "",
            "details": [],
        }
    )
    return f"{record.to_json_line()}\n"


def _follow_output(
    place: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *, unknown: bool
) -> list[str]:
    """The lines ``dev-org follow`` prints for the log, after checking it exits 0."""
    place.mkdir()
    lines = [_log_line("delivery.picked", 1, 30, {"title": "T"})]
    lines.append(_log_line("delivery.started", 2, 20, {}))
    if unknown:
        lines.append(_log_line(UNKNOWN, 3, 1, {"reason": "future"}))
    lines.append(_log_line("work.committed", 4, 15, {"subject": "s"}))
    (place / "events.jsonl").write_text("".join(lines), encoding="utf-8")
    monkeypatch.setenv("DEVORG_LOG_DIR", str(place))
    monkeypatch.setenv("NO_COLOR", "1")
    assert cli.main(["follow"]) == 0
    return [_READ_AT.sub(", read <clock>", line) for line in capsys.readouterr().out.splitlines()]


def test_dev_org_follow_prints_the_same_with_an_unknown_event(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org follow`` draws no state from an unknown event; only its own line names it (LOG-R3)."""
    without = _follow_output(tmp_path / "base", monkeypatch, capsys, unknown=False)
    with_unknown = _follow_output(tmp_path / "with", monkeypatch, capsys, unknown=True)
    named = [line for line in with_unknown if f"unknown event  {UNKNOWN}" in line]
    assert len(named) == 1
    assert [line for line in with_unknown if line not in named] == without


#: The known events of the voice records: one merged, one opened, one loop change.
_VOICE_EVENTS: list[dict[str, object]] = [
    {"at": "2026-12-15T12:30:00Z", "issue": 11, "group": "done", "name": "pr.merged"},
    {"at": "2026-12-15T13:00:00Z", "issue": 12, "group": "opened", "name": "pr.opened"},
    {"at": "2026-12-15T13:10:00Z", "group": "loop", "name": "loop.started"},
]
#: What a newer writer adds: a kind in a group this reader never saw, and one with no group.
_NEWER_EVENTS: list[dict[str, object]] = [
    {"at": "2026-12-15T12:45:00Z", "issue": 11, "group": "handover", "name": UNKNOWN},
    {"at": "2026-12-15T13:05:00Z", "issue": 12, "name": UNKNOWN},
]


def _voice_says(place: Path, events: list[dict[str, object]]) -> dict[str, object]:
    """The ``say`` of every look tool, read from a records folder holding these events."""
    place.mkdir()
    (place / "clock.txt").write_text("2026-12-15T14:00:00Z\n", encoding="utf-8")
    (place / "log.json").write_text(json.dumps({"events": events}), encoding="utf-8")
    service = LookService(fixture_dir=place, last_asked=datetime(2026, 12, 15, 12, 0, tzinfo=UTC))
    calls: list[tuple[str, dict[str, object]]] = [(tool, {}) for tool in sorted(LOOK_TOOLS)]
    calls += [("devorg_recap", {"period": period}) for period in ("today", "yesterday")]
    calls += [("devorg_delivery", {"issue": 11})]
    return {f"{tool} {args}": build_say(service.call(tool, args)) for tool, args in calls}


def test_the_voice_look_tools_say_the_same_with_an_unknown_event(tmp_path: Path) -> None:
    """Every voice look tool says the same words with or without the unknown events."""
    with_unknown = sorted([*_VOICE_EVENTS, *_NEWER_EVENTS], key=lambda event: str(event["at"]))
    without = _voice_says(tmp_path / "base", _VOICE_EVENTS)
    assert all(isinstance(said, str) and said for said in without.values())
    assert _voice_says(tmp_path / "with", with_unknown) == without
