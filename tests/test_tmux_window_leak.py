"""Finished deliveries close their tmux windows (issue #5119).

On 27.12 dev-org's own ``devorg`` session held 1796 delivery windows, each with
an idle shell, about 13 GB in all: a window closed only on ``cleanup.done``, so
a delivery that ended any other way kept it for good. Now only an issue with a
live attempt keeps one, and every other delivery window goes on one pass.
"""

from __future__ import annotations

import json
import os
import types
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log import LogRecord
from dev_org.core.run.sessions import tmux as tmux_core
from dev_org.core.run.sessions.tmux import TmuxSessions, live
from dev_org.entries.commands.check import check_workers
from dev_org.entries.commands.doctor import checks
from dev_org.foundation.state import forms
from dev_org.service.journal.sinks import records as sinks_records
from dev_org.service.loop.loop_wiring import tmux as loop_tmux

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

    import pytest

    from dev_org.model.machines import hub_checks

_NOW = datetime(2026, 12, 27, 9, 30, tzinfo=UTC)

#: The doctor's own tmux check, by the name ``dev-org doctor`` runs it under.
_TMUX_CHECK = "_check_tmux"

#: The loop tick's list of issues that keep a window.
_TICK_ISSUES = "_tmux_tick_issues"


class _FakeTmux:
    """A tmux double holding one ``devorg`` session's windows as marks."""

    def __init__(self) -> None:
        """Start with a marked session and its ``status`` and ``loop`` windows."""
        self.windows: dict[str, dict[str, str]] = {
            "@0": {"index": "0", "view": "status", "issue": ""},
            "@1": {"index": "1", "view": "loop", "issue": ""},
        }
        self.next_id = 10
        self.session_killed = False

    def add_delivery(self, issue: int) -> None:
        """Lay a delivery window for ``issue``, as an earlier pass left it."""
        self.windows[f"@{self.next_id}"] = {"index": str(issue), "view": "", "issue": str(issue)}
        self.next_id += 1

    def issues(self) -> list[int]:
        """The issues whose delivery window is still open."""
        return sorted(int(w["issue"]) for w in self.windows.values() if w["issue"])

    def run(self, command: list[str]) -> tuple[int, str]:
        """Answer the few tmux commands the frame sends."""
        verb = command[1]
        handler = {
            "list-windows": self._list,
            "show-options": lambda _c: (0, "1\n"),
            "new-window": self._new,
            "set-window-option": self._set,
            "kill-window": self._kill,
            "kill-session": self._kill_session,
            "kill-server": self._kill_session,
        }.get(verb)
        return handler(command) if handler is not None else (0, "")

    def _list(self, _command: list[str]) -> tuple[int, str]:
        lines = [f"{wid}|{w['index']}|{w['view']}|{w['issue']}" for wid, w in self.windows.items()]
        return 0, "\n".join(lines)

    def _new(self, _command: list[str]) -> tuple[int, str]:
        wid = f"@{self.next_id}"
        self.next_id += 1
        self.windows[wid] = {"index": str(self.next_id + 500), "view": "", "issue": ""}
        return 0, wid

    def _set(self, command: list[str]) -> tuple[int, str]:
        wid, key, value = command[3].split(":")[-1], command[4], command[5]
        window = self.windows.get(wid)
        if window is not None and key in {"@devorg_issue", "@devorg_view"}:
            window["issue" if key == "@devorg_issue" else "view"] = value
        return 0, ""

    def _kill(self, command: list[str]) -> tuple[int, str]:
        self.windows.pop(command[3].split(":")[-1], None)
        return 0, ""

    def _kill_session(self, _command: list[str]) -> tuple[int, str]:
        self.session_killed = True
        return 0, ""


def _record(event_type: str, issue: int, at: datetime) -> LogRecord:
    """One log record of ``event_type`` for ``issue`` at ``at``."""
    return LogRecord.from_dict({"event_type": event_type, "issue": issue, "occurred_at": at})


def _claim(root: pathlib.Path, issue: int, pid: int) -> None:
    """Write a claim on ``issue`` held by process ``pid``."""
    root.mkdir(parents=True, exist_ok=True)
    record = {"external_id": f"GH-{issue}", "attempt_id": f"a-{issue}", "pid": pid, "started_at": ""}
    (root / f"GH-{issue}.json").write_text(json.dumps(record), encoding="utf-8")


def test_only_the_running_issue_keeps_its_window_after_one_reconcile(tmp_path: pathlib.Path) -> None:
    """A finished, a refused and a running issue: one pass leaves only the running one."""
    started = _NOW - timedelta(minutes=10)
    records = [
        _record("delivery.started", 101, started),
        _record("delivery.finished", 101, started + timedelta(minutes=5)),
        _record("delivery.started", 102, started),
        _record("delivery.refused", 102, started + timedelta(minutes=1)),
        _record("delivery.started", 103, started),
    ]
    claims = tmp_path / "claims"
    _claim(claims, 101, pid=1)  # a claim its finished process left behind
    _claim(claims, 103, pid=2)
    keep = live.live_issues(records, claims, now=_NOW, alive=lambda pid: pid == 2)
    tmux = _FakeTmux()
    for issue in (101, 102, 103):
        tmux.add_delivery(issue)
    TmuxSessions(run=tmux.run).reconcile(keep)
    assert tmux.issues() == [103]
    assert {w["view"] for w in tmux.windows.values()} >= {"status", "loop"}
    assert not tmux.session_killed


def test_a_live_claim_alone_keeps_a_window(tmp_path: pathlib.Path) -> None:
    """A claim held by a live process keeps its issue even with no log at all."""
    claims = tmp_path / "claims"
    _claim(claims, 7, pid=42)
    assert live.live_issues([], claims, now=_NOW, alive=lambda pid: pid == 42) == [7]


def test_an_open_session_that_went_silent_counts_as_gone(tmp_path: pathlib.Path) -> None:
    """A restart leaves an open session with nothing behind it; past the limit it loses its window."""
    old = _NOW - live.SILENT_LIMIT - timedelta(minutes=1)
    records = [_record("delivery.started", 9, old), _record("delivery.started", 10, _NOW)]
    assert live.live_issues(records, tmp_path / "none", now=_NOW, alive=lambda _pid: False) == [10]


def test_the_loop_tick_keeps_windows_only_for_live_attempts(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The loop's tick reads the log and the claims, and a finished delivery is left out."""
    records = [_record("delivery.started", 31, _NOW), _record("delivery.finished", 31, _NOW)]
    claims = tmp_path / "claims"
    _claim(claims, 32, pid=os.getpid())
    store = types.SimpleNamespace(read_all=lambda: records)
    monkeypatch.setattr(sinks_records, "log_store", lambda: store)
    monkeypatch.setattr(forms, "claims_dir", lambda: claims)
    tick_issues: Callable[[], list[int]] = getattr(loop_tmux, _TICK_ISSUES)
    assert tick_issues() == [32]


def test_leftover_windows_are_counted_for_the_doctor() -> None:
    """The frame counts its delivery windows and never the role windows."""
    tmux = _FakeTmux()
    for issue in (5, 6, 7):
        tmux.add_delivery(issue)
    assert TmuxSessions(run=tmux.run).delivery_window_count() == 3


def _doctor_tmux_row(monkeypatch: pytest.MonkeyPatch, windows: int, lanes: int) -> hub_checks.Check:
    """The doctor's tmux row on a session holding ``windows`` delivery windows and ``lanes`` lanes."""
    tmux = _FakeTmux()
    for issue in range(200, 200 + windows):
        tmux.add_delivery(issue)
    monkeypatch.setattr(tmux_core, "tmux_available", lambda: True)
    monkeypatch.setattr(tmux_core, "TmuxSessions", lambda: TmuxSessions(run=tmux.run))
    monkeypatch.setattr(check_workers, "loop_lanes", lambda: lanes)
    check: Callable[[], hub_checks.Check] = getattr(checks, _TMUX_CHECK)
    return check()


def test_doctor_warns_when_delivery_windows_outnumber_the_lanes(monkeypatch: pytest.MonkeyPatch) -> None:
    """More delivery windows than lanes is a tmux note that names the count."""
    row = _doctor_tmux_row(monkeypatch, windows=5, lanes=2)
    assert row.state == "note"
    assert "5 delivery windows" in row.found
    assert "2 lanes" in row.found


def test_doctor_is_quiet_while_the_windows_fit_the_lanes(monkeypatch: pytest.MonkeyPatch) -> None:
    """As many delivery windows as lanes is no finding."""
    row = _doctor_tmux_row(monkeypatch, windows=2, lanes=2)
    assert (row.state, row.found) == ("ok", "installed")
