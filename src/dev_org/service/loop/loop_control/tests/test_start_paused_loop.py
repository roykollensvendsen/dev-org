"""Starting a paused loop tests the cause of its pause again (DEL-R9, issue #6797).

Before this change a start on a loop still paused said one line without a
``why:`` or a ``next:``, and a start that lifted a broken-checks pause said
the loop was already running, as if nothing had changed. These tests run
``dev-org start`` through the command line, with the check on main played
by a stand-in, and read what it says, what it exits with and what it keeps.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.model.machines import hub_checks
from dev_org.service.loop.loop_control import checks_pause, refusal_pause
from dev_org.service.loop.loop_control.checks_pause import ChecksPauseFile
from dev_org.service.loop.loop_control.refusal_pause import RefusalPauseFile

if TYPE_CHECKING:
    import pathlib

CHECK = "uv run pytest"


@pytest.fixture(autouse=True)
def state_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> pathlib.Path:
    """A fresh state folder and home, on a hub whose checks all hold (DEL-R33)."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(hub_checks, "first_missing", lambda _facts: None)
    return tmp_path / "state" / "dev-org"


def _main_check(monkeypatch: pytest.MonkeyPatch, *, passes: bool) -> None:
    """Play the check on a fresh copy of main: it passes, or it still fails."""
    failure = None if passes else f"{CHECK} still fails on main"
    monkeypatch.setattr(checks_pause, "failed_on_main", lambda _paused, _run=None: failure)


def _paused_on_checks() -> ChecksPauseFile:
    """A running loop paused because every delivery failed the same check (DEL-R64)."""
    pause = ChecksPauseFile(checkout=None)
    pause.store({"reason": "checks_broken", "check": CHECK, "issues": ["1", "2", "3"]})
    return pause


def _start(capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    """Run ``dev-org start`` and return its exit code and what it said."""
    capsys.readouterr()
    code = cli.main(["start"])
    return code, capsys.readouterr().out


def test_start_resumes_a_loop_whose_pause_cause_is_gone(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: the check passes on main again; start lifts the pause, says the loop runs, and exits 0."""
    assert _start(capsys)[0] == 0
    pause = _paused_on_checks()
    _main_check(monkeypatch, passes=True)

    code, out = _start(capsys)

    assert code == 0
    assert "the pause for broken checks is lifted" in out
    assert "the loop is running" in out
    assert "already running" not in out
    assert not pause.path.exists()


def test_start_keeps_a_paused_loop_paused_while_its_cause_holds(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: the check still fails on main; start changes nothing, says why and what next, and exits 1."""
    assert _start(capsys)[0] == 0
    pause = _paused_on_checks()
    before = pause.path.read_text(encoding="utf-8")
    _main_check(monkeypatch, passes=False)

    code, out = _start(capsys)

    assert code == 1
    assert "stays paused on broken checks; nothing was changed" in out
    assert f"  why:  {CHECK} still fails on main\n" in out
    assert f"  next: make {CHECK} pass on main, then dev-org start\n" in out
    assert pause.path.read_text(encoding="utf-8") == before


def test_start_keeps_a_refusal_pause_until_its_reset(capsys: pytest.CaptureFixture[str]) -> None:
    """AC2: a provider's limit that resets later keeps the pause, with the reset on the ``why:`` line."""
    assert _start(capsys)[0] == 0
    resumes = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    pause = RefusalPauseFile()
    pause.store({"reason": "limit_reached", "error": "limit", "resumes": resumes})

    code, out = _start(capsys)

    assert code == 1
    assert f"  why:  the provider's limit resets at {resumes}; {refusal_pause.WAITS}\n" in out
    assert "  next: nothing; the loop resumes by itself at the reset" in out
    assert pause.path.exists()


def _paused_on_refusal(hours: int) -> RefusalPauseFile:
    """A provider-refusal pause whose limit resets ``hours`` from now (DEL-R20)."""
    resumes = (datetime.now(UTC) + timedelta(hours=hours)).isoformat()
    pause = RefusalPauseFile()
    pause.store({"reason": "limit_reached", "error": "limit", "resumes": resumes})
    return pause


def test_start_lifts_both_pauses_when_both_causes_are_gone(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: checks pass on main and the reset has passed; start lifts both pauses and exits 0."""
    assert _start(capsys)[0] == 0
    checks, refusal = _paused_on_checks(), _paused_on_refusal(-1)
    _main_check(monkeypatch, passes=True)

    code, out = _start(capsys)

    assert code == 0
    assert "the pause for broken checks is lifted" in out
    assert refusal_pause.LIFTED in out
    assert "the loop is running" in out
    assert not checks.path.exists()
    assert not refusal.path.exists()


def test_start_held_on_checks_leaves_a_refusal_pause_alone(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: checks still fail on main; start exits 1 and leaves the refusal pause as it was."""
    assert _start(capsys)[0] == 0
    _paused_on_checks()
    refusal = _paused_on_refusal(-1)
    before = refusal.path.read_text(encoding="utf-8")
    _main_check(monkeypatch, passes=False)

    code, out = _start(capsys)

    assert code == 1
    assert "stays paused on broken checks" in out
    assert refusal_pause.LIFTED not in out
    assert refusal.path.read_text(encoding="utf-8") == before


def test_start_tests_the_pause_cause_again(
    capsys: pytest.CaptureFixture[str], state_dir: pathlib.Path
) -> None:
    """AC3: with the loop running and no pause, start starts nothing, says so and since when, and exits 0."""
    assert _start(capsys)[0] == 0
    state_file = state_dir / "loop-state.json"
    before = state_file.read_text(encoding="utf-8")

    code, out = _start(capsys)

    assert code == 0
    assert "the loop is already running since " in out
    assert "nothing was started" in out
    assert state_file.read_text(encoding="utf-8") == before
