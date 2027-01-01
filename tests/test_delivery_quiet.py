"""DEL-R18: a quiet attempt is recorded once, shown as quiet, and never ended (issue #5477).

A real board loop looks at one running delivery on a fake clock. Its quiet
watch reads the trace the engine writes, and its events go through the real
loop sink to the same trace and to a durable store, which ``dev-org status``
then reads. The delivery itself is a thread that waits until the test ends it.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.quiet_lanes import QuietWatch
from dev_org.entries.commands import status as status_module
from dev_org.entries.commands.status import gather
from dev_org.entries.commands.work import quiet_wiring
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.service import settings
from dev_org.service.journal.sinks.records import event_store_sink
from dev_org.service.loop import loop_control, loop_events

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: When the attempt started, on the fake clock.
T0 = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)

_ISSUE = BoardIssue(
    external_id="13",
    title="Prices show two decimals everywhere",
    labels=frozenset({"ready", "prio:2", "type:delivery"}),
    has_open_pr=False,
    body="## Expected files\n\n- src/shop/cart.py\n",
    dependencies={},
)
_ATTEMPT = SimpleNamespace(id="a-13", status="running", started_at=T0, ended_at=None)


class _Rig:
    """One running delivery, the loop that watches it, and the clock they share."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = T0
        self.trace = tmp_path / "follow.jsonl"
        self.store = InMemoryStore()
        self.events: list[str] = []
        monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
        monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
        monkeypatch.setattr(loop_events, "datetime", SimpleNamespace(now=lambda _tz=None: self.now))
        durable = event_store_sink(self.store)
        self.durable = durable
        sink = loop_events.loop_event_sink(durable=durable)

        def on_event(event_type: str, payload: dict[str, object]) -> None:
            self.events.append(event_type)
            sink(event_type, payload)

        self.release = threading.Event()
        self.delivered: list[str] = []
        self.stop = False
        self.loop = BoardLoop(
            fetch=lambda: [_ISSUE],
            deliver=self._deliver,
            select_fn=lambda issues, **_how: next(iter(issues), None),
            on_event=on_event,
            stop_requested=lambda: "test" if self.stop else None,
        )
        self.loop.quiet_watch = QuietWatch(
            last_sign=lambda issue: quiet_wiring.last_sign(self.trace, issue), now=lambda: self.now
        )
        self.engine("session.started")
        self._go = threading.Semaphore(0)
        self._looked = threading.Semaphore(0)
        self.runner = threading.Thread(target=self._run, daemon=True)
        self.runner.start()
        assert self._looked.acquire(timeout=10)  # the first look picked the issue

    def _deliver(self, issue: BoardIssue) -> None:
        """The delivery: it runs, without a word, until the test lets it end."""
        self.delivered.append(issue.external_id)
        self.release.wait(timeout=60)

    def _sleep(self, _seconds: float) -> None:
        """The loop's pause between looks: it lasts until the test takes the next look.

        Once the test has ended the rig, a pause returns at once: the loop's drain
        polls with this same pause while the delivery finishes, and a pause that
        waited for a look no test will take held the drain past ``end``'s join.
        """
        if self.stop:
            return
        self._looked.release()
        self._go.acquire(timeout=60)

    def _run(self) -> None:
        self.loop.run(sleep=self._sleep, interval_s=600)

    def end(self) -> None:
        """Stop the loop, let the delivery end, and wait for both."""
        self.stop = True
        self.release.set()
        self._go.release()
        self.runner.join(timeout=30)
        assert not self.runner.is_alive()

    def engine(self, kind: str) -> None:
        """The engine writes one event of the attempt now, to the trace and the durable store."""
        record: dict[str, object] = {
            "event_type": kind,
            "task_id": "t-GH-13",
            "attempt_id": "a-13",
            "source": "claude-code",
            "occurred_at": self.now.isoformat(),
            "payload": {},
        }
        with self.trace.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
        self.durable(record)

    def look_at(self, minutes: float) -> None:
        """Move the clock to ``minutes`` after the start and let the loop take one look."""
        self.now = T0 + timedelta(minutes=minutes)
        self._go.release()
        assert self._looked.acquire(timeout=10)

    def quiets(self) -> int:
        """How many ``delivery.quiet`` records the attempt has in the durable store and the trace."""
        stored = [e for e in self.store.events_for_attempt("a-13") if e.event_type == "delivery.quiet"]
        traced = [line for line in self.trace.read_text().splitlines() if '"delivery.quiet"' in line]
        assert len(stored) == len(traced)
        return len(stored)

    def status_word(self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> str:
        """The state word ``dev-org status`` shows for issue 13 now."""
        store = self.store
        monkeypatch.setenv("LC_ALL", "C.UTF-8")
        monkeypatch.delenv("COLUMNS", raising=False)
        monkeypatch.setattr(status_module, "_now", lambda: self.now)
        monkeypatch.setattr(status_module, "_board", lambda _repo: [_ISSUE])
        log = SimpleNamespace(events_for_attempt=store.events_for_attempt)
        monkeypatch.setattr(status_module, "_store", lambda: log)
        monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: _ATTEMPT)
        monkeypatch.setattr(gather, "_settle", lambda _store, held, **_when: (held, True))
        monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))
        assert cli.main(["status"]) == 0
        lines = capsys.readouterr().out.splitlines()
        index = next(i for i, line in enumerate(lines) if "#13 " in line)
        return lines[index + 1].split()[0].rstrip(",")


def test_ten_silent_minutes_write_one_quiet_shown_as_quiet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: one ``delivery.quiet`` after ten silent minutes, however many looks follow."""
    rig = _Rig(tmp_path, monkeypatch)
    rig.look_at(9)
    assert rig.quiets() == 0
    assert rig.status_word(monkeypatch, capsys) == "running"
    for minutes in (10, 11, 15, 30, 59):
        rig.look_at(minutes)
    assert rig.quiets() == 1
    assert rig.status_word(monkeypatch, capsys) == "quiet"
    rig.end()


def test_a_sign_of_life_shows_running_and_a_new_silence_counts_anew(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: the next sign of life shows running; ten more silent minutes write a second quiet."""
    rig = _Rig(tmp_path, monkeypatch)
    rig.look_at(10)
    assert rig.quiets() == 1
    rig.now = T0 + timedelta(minutes=12)
    rig.engine("work.edited")
    rig.look_at(13)
    assert rig.quiets() == 1
    assert rig.status_word(monkeypatch, capsys) == "running"
    rig.look_at(21)
    assert rig.quiets() == 1
    rig.look_at(22)
    rig.look_at(40)
    assert rig.quiets() == 2
    assert rig.status_word(monkeypatch, capsys) == "quiet"
    rig.end()


def test_no_silence_ends_or_kills_the_attempt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Criterion 3: a day of silence, looked at every ten minutes, leaves the delivery running."""
    rig = _Rig(tmp_path, monkeypatch)
    for step in range(1, 24 * 6 + 1):
        rig.look_at(step * 10)
    ended = {"attempt.stalled", "loop.failed", "delivery.ended", "loop.delivered"}
    assert not ended & set(rig.events)
    assert rig.delivered == ["13"]
    assert rig.quiets() == 1
    rig.end()
    assert "loop.delivered" in rig.events
