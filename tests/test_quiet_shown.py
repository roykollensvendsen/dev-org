"""DEL-R18 and CLI-R15: a quiet attempt is shown as quiet, then running again.

The loop writes ``delivery.quiet`` once when a running attempt has shown no
sign of life for a while. ``dev-org status`` reads it from the durable log and
shows the attempt with the mark and word ``quiet``; the attempt's next sign of
life shows it ``running`` again, there and in its delivery window. A reader
that does not draw the quiet goes on past it (LOG-R33).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.board.issues.work_view import WorkView
from dev_org.core.observe.log.log import make_record
from dev_org.core.observe.views.views import windows
from dev_org.entries.commands import status as status_module
from dev_org.entries.commands.status import gather
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.state.trace_records import trace
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from dev_org.core.observe.log.log import LogRecord

#: The moment ``status`` reads the story at.
NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)
#: The window's zone and read moment: three minutes after the quiet was written.
CET = timezone(timedelta(hours=1), "CET")
READ_AT = datetime(2026, 12, 2, 9, 44, tzinfo=CET)

_ISSUE = BoardIssue(
    external_id="13",
    title="Prices show two decimals everywhere",
    labels=frozenset({"ready", "prio:2"}),
    has_open_pr=False,
    body="## Expected files\n\n- src/shop/cart.py\n",
    dependencies={},
)
_ATTEMPT = SimpleNamespace(id="a-13", status="running", started_at=NOW - timedelta(minutes=14), ended_at=None)


def _event(kind: str, minutes_ago: float) -> SimpleNamespace:
    """One event of the attempt, as the durable log hands it back."""
    return SimpleNamespace(
        event_type=kind,
        payload={"lane": "a"},
        source="loop",
        occurred_at=NOW - timedelta(minutes=minutes_ago),
    )


class _Log:
    """A durable log holding one attempt's events, read-only."""

    def __init__(self, events: list[SimpleNamespace]) -> None:
        self.events = events

    def events_for_attempt(self, _attempt_id: str) -> list[SimpleNamespace]:
        """The attempt's events, in the order they were written."""
        return list(self.events)


def _status_line_of_13(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], log: _Log
) -> list[str]:
    """Run ``dev-org status`` over one running attempt and return issue 13's two lines."""
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.delenv("COLUMNS", raising=False)
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: [_ISSUE])
    monkeypatch.setattr(status_module, "_store", lambda: log)
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: _ATTEMPT)
    monkeypatch.setattr(gather, "_settle", lambda _store, held, **_when: (held, True))
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))
    assert cli.main(["status"]) == 0
    lines = capsys.readouterr().out.splitlines()
    index = next(i for i, line in enumerate(lines) if "#13 " in line)
    return lines[index : index + 2]


def test_status_shows_an_attempt_whose_newest_record_is_quiet_as_quiet(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: the newest record is ``delivery.quiet``, so the mark and word are quiet."""
    log = _Log([_event("session.started", 14), _event("work.edited", 4), _event("delivery.quiet", 1)])
    first, second = _status_line_of_13(monkeypatch, capsys, log)
    assert first.startswith("‖ #13 ")
    assert second.lstrip().startswith("quiet")


def test_status_shows_running_again_after_a_sign_of_life(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: a sign of life after the quiet shows the attempt running in ``status``."""
    log = _Log(
        [
            _event("session.started", 14),
            _event("delivery.quiet", 3),
            _event("operator.said", 2),
            _event("work.edited", 1),
        ]
    )
    first, second = _status_line_of_13(monkeypatch, capsys, log)
    assert first.startswith("● #13 ")
    assert second.lstrip().startswith("running")


def test_the_operators_words_do_not_end_the_quiet(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The operator speaking to a quiet attempt is no sign of life from it."""
    log = _Log([_event("session.started", 14), _event("delivery.quiet", 3), _event("operator.said", 1)])
    first, _second = _status_line_of_13(monkeypatch, capsys, log)
    assert first.startswith("‖ #13 ")


def _window_record(event_type: str, payload: dict[str, object], when: str, text: str) -> LogRecord:
    """One log record of issue 13's first attempt for the delivery window.

    An edit is the engine's own claim, as the loop journals it.
    """
    edit = event_type == "work.edited"
    return make_record(
        event_type,
        "example/shop",
        payload,
        occurred_at=when,
        issue=13,
        attempt=1,
        text=text,
        source="engine" if edit else "dev-org",
        claimed=("files",) if edit else (),
    )


def _quiet_story() -> list[LogRecord]:
    """Issue 13 picked, started, edited once, then gone quiet for ten minutes."""
    started = {
        "engine": "opencode",
        "model": "m1",
        "node": "local",
        "branch": "devorg/13-two-decimal-prices",
        "of": 3,
        "failures": 0,
        "ends_by": "2026-12-02T08:51:02Z",
        "kept": None,
        "engine_session": None,
    }
    quiet = {
        "silent_s": 600,
        "last_sign_at": "2026-12-02T08:30:40Z",
        "engine_alive": None,
        "ends_by": "2026-12-02T08:51:02Z",
    }
    edited: dict[str, object] = {"files": ["shop/cart.py"]}
    return [
        _window_record(
            "delivery.picked",
            {"title": "T", "priority": 2, "reason": "highest_priority"},
            "2026-12-02T08:21:00Z",
            "T",
        ),
        _window_record("delivery.started", started, "2026-12-02T08:21:02Z", "attempt 1"),
        _window_record("work.edited", edited, "2026-12-02T08:30:40Z", "shop/cart.py"),
        _window_record("delivery.quiet", quiet, "2026-12-02T08:40:40Z", "no sign of life for 10m 00s"),
    ]


def _window_head(records: list[LogRecord]) -> str:
    """Row 1 of issue 13's delivery window."""
    lines = windows.render_delivery_window(
        windows.DeliveryInput(records=records, issue=13, width=40, height=19, read_at=READ_AT)
    )
    return lines[0]


def test_the_delivery_window_shows_running_again_after_a_sign_of_life() -> None:
    """Criterion 2: quiet in the window until the next sign of life, then running."""
    story = _quiet_story()
    assert _window_head(story).startswith("‖ #13 quiet")
    edited: dict[str, object] = {"files": ["shop/money.py"]}
    alive = _window_record("work.edited", edited, "2026-12-02T08:42:00Z", "shop/money.py")
    assert _window_head([*story, alive]).startswith("● #13 running")


def test_a_view_that_does_not_know_the_quiet_skips_it(tmp_path: Path) -> None:
    """Criterion 3: the tmux work view reads past ``delivery.quiet`` and keeps what follows."""
    lines = [
        {
            "event_type": "loop.picked",
            "task_id": "t-GH-13",
            "occurred_at": "2026-12-02T08:21:00Z",
            "payload": {"title": "T", "priority": 2},
        },
        {
            "event_type": "delivery.quiet",
            "task_id": "t-GH-13",
            "occurred_at": "2026-12-02T08:40:40Z",
            "payload": {"silent_s": 600},
        },
        {
            "event_type": "delivery.finished",
            "task_id": "t-GH-13",
            "occurred_at": "2026-12-02T08:45:00Z",
            "payload": {"outcome": "success"},
        },
    ]
    path = tmp_path / "follow.jsonl"
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    store = InMemoryStore()
    trace.load_trace(path, store)
    assert WorkView(store=store).snapshot() is not None
    kinds = [event.event_type for task in store.all_tasks() for event in store.events_for_task(task.id)]
    assert "delivery.finished" in kinds
