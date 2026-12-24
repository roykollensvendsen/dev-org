"""Stopping one issue ends its running attempt once (issue #2170)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from dev_org import cli
from dev_org.commands import stop_issue, stop_issue_wiring

if TYPE_CHECKING:
    import pathlib

    import pytest


class _FakeLog:
    """A test double for the log store: it keeps every record it is given."""

    appended: ClassVar[list[Any]] = []

    def __init__(self, place: str, *, clock: object) -> None:
        del place, clock

    def append(self, record: Any) -> Any:
        _FakeLog.appended.append(record)
        return record


def _store(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> dict[str, dict[str, Any]]:
    """An attempts store held in memory, with one running attempt for issue 17."""
    attempts: dict[str, dict[str, Any]] = {"17": {"phase": "running", "attempt": 2, "commits": 3}}
    saved: list[dict[str, dict[str, Any]]] = []
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(stop_issue, "_seam_state_dir", lambda: tmp_path)
    monkeypatch.setattr(stop_issue, "load_attempts", lambda _place: attempts)
    monkeypatch.setattr(stop_issue, "_save_attempts", lambda _place, data: saved.append(data))
    monkeypatch.setattr(stop_issue, "FileLogStore", _FakeLog)
    monkeypatch.delenv(stop_issue_wiring.BOARD_DIR_ENV, raising=False)
    _FakeLog.appended = []
    return attempts


def test_stopping_an_issue_ends_its_attempt_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org stop 17`` records one end, and a second stop finds nothing running."""
    attempts = _store(monkeypatch, tmp_path)
    assert cli.main(["stop", "17"]) == 0
    assert len(_FakeLog.appended) == 1
    record = _FakeLog.appended[0]
    assert record.event_type == "delivery.finished"
    assert record.payload["reason"] == "stopped_by_operator"
    assert attempts["17"]["phase"] == "stopped"
    assert cli.main(["stop", "17"]) == 1
    assert len(_FakeLog.appended) == 1
    assert "has no attempt running" in capsys.readouterr().err
