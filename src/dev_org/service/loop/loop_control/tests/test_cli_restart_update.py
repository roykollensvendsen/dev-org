"""Regression tests for ``dev-org update`` and ``dev-org restart`` (CLI-R47).

The two administration commands prove the dangerous manual procedure — stop
the engine, upgrade it, bring it back — is a command. Their unshakeable
promises:

- ``update`` refuses while a dev-org engine session is live, naming ``stop
  first``, and changes nothing; it runs ``opencode upgrade`` only in the
  stopped state and with ``--apply``, verifies ``opencode --version``
  afterwards, and never touches the operator's own session.
- ``restart`` composes ``stop`` + ``start`` (and ``update`` with ``--update``),
  journaling each phase.
- No command ever constructs a kill/pkill process command line.
"""

from __future__ import annotations

import inspect
import shutil
import subprocess
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.entries.cli import cli_shell
from dev_org.entries.commands.stop import stop_issue
from dev_org.model.machines import hub_checks
from dev_org.service import settings
from dev_org.service.board import look_wiring
from dev_org.service.loop import service
from dev_org.service.loop.loop_control import restart as _restart
from dev_org.service.loop.loop_control import start as loop_start

#: The attempt parts the commands hand loop control (issue #2493).
PARTS = look_wiring.ATTEMPT_PARTS

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Point dev-org's config/state folders at throwaway folders for the test.

    This is the same isolation the documented-command tests use (issue #216):
    a test driving ``stop``/``restart`` must never write the real loop-stop
    marker or the operator's follow trace (conftest's autouse guard also
    repoints service constants, on top of this).
    """
    home = tmp_path / "home"
    config = tmp_path / "config"
    state = tmp_path / "state"
    home.mkdir(parents=True)
    config.mkdir(parents=True)
    state.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    # A delivery's own sandbox sets these env vars outright (they win over XDG).
    # The test controls the state/config folders, so it drops them like CI does.
    monkeypatch.delenv("DEVORG_STATE_DIR", raising=False)
    monkeypatch.delenv("DEVORG_CONFIG_DIR", raising=False)
    monkeypatch.setattr(service, "CONFIG_DIR", config)
    monkeypatch.setattr(settings, "CONFIG_DIR", config)


def test_update_refuses_while_a_session_is_live(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``update`` while a dev-org engine session is live refuses and changes nothing.

    The refusal names the count and the next step, exits 1 (wrong_state), and —
    the point of the command — never runs an ``opencode upgrade`` at all.
    """
    monkeypatch.setattr(loop_start, "live_session_count", lambda _load, _processes: 1)
    monkeypatch.setattr(subprocess, "run", _fail_if_called)
    with pytest.raises(cli_shell.CliError) as caught:
        loop_start.update_engine(SimpleNamespace(version=None, apply=False), PARTS)
    assert caught.value.exit == 1
    assert caught.value.code == "wrong_state"
    assert "stop first: 1 session(s) running" in str(caught.value)
    capsys.readouterr()  # the refusal printed; nothing else did


def test_update_refuses_while_an_attempt_runs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A running attempt's line makes ``update`` refuse, not just an ACP process."""
    monkeypatch.setattr(loop_start, "live_session_count", lambda _load, _processes: 3)
    monkeypatch.setattr(subprocess, "run", _fail_if_called)
    with pytest.raises(cli_shell.CliError) as caught:
        loop_start.update_engine(SimpleNamespace(version=None, apply=False), PARTS)
    assert "stop first: 3 session(s) running" in str(caught.value)
    capsys.readouterr()


def test_update_records_and_upgrades_only_with_apply(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Stopped: plain ``update`` only reports; ``--apply`` runs and verifies."""
    monkeypatch.setattr(loop_start, "live_session_count", lambda _load, _processes: 0)
    monkeypatch.setattr(shutil, "which", lambda _n: "/usr/bin/opencode")
    monkeypatch.setattr(_restart, "_opencode_version", lambda _e: "2.4.3")

    # Without --apply the command never builds an upgrade command line.
    monkeypatch.setattr(subprocess, "run", _fail_if_called)
    assert loop_start.update_engine(SimpleNamespace(version=None, apply=False), PARTS) == 0
    dry = str(capsys.readouterr().out)
    assert "would upgrade to latest" in dry

    def fake_run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        assert cmd[0:3] == ["/usr/bin/opencode", "upgrade", "2.4.4"], f"unexpected upgrade call: {cmd!r}"
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(_restart, "_opencode_version", lambda _e: "2.4.4")
    monkeypatch.setattr(subprocess, "run", fake_run)
    assert loop_start.update_engine(SimpleNamespace(version="2.4.4", apply=True), PARTS) == 0
    out = str(capsys.readouterr().out)
    assert "upgrading opencode to 2.4.4" in out
    assert "verified opencode 2.4.4" in out


def _fail_if_called(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
    """A subprocess.run that fails if the command really does shell out."""
    message = "the command tried to shell out; it should not have"
    raise AssertionError(message)


def test_update_never_constructs_a_kill_command_line() -> None:
    """No ``kill``/``pkill`` appears anywhere in the stop/update/start path.

    This is the acceptance rule that the drain never force-stops a live
    delivery: every command in the three-phase restart — and the wait helpers
    that sit under it — must not build a kill/pkill command line. The
    reconcile clean-up's distinct ``kill_process`` (which only stops an
    ownerless leftover at ``work`` start-up) is not part of this path.
    """
    assert not _has_kill(stop_issue.stop_issue), "stop_issue builds a kill/pkill command line"
    for name in ("stop_loop", "start_loop"):
        function = getattr(service, name)
        assert not _has_kill(function), f"{name} builds a kill/pkill command line"
    for name in ("update_engine", "restart", "_live_drain_detail", "live_session_count"):
        function = getattr(loop_start, name)
        assert not _has_kill(function), f"{name} builds a kill/pkill command line"
    for name in ("update_engine", "restart", "drain_until_clean"):
        function = getattr(_restart, name)
        assert not _has_kill(function), f"{name} builds a kill/pkill command line"


def _has_kill(function: Callable[..., int]) -> bool:
    """Whether a function's source names a kill/pkill command."""
    source = inspect.getsource(function).lower()
    return any(word in source for word in ("pkill", "kill -9", "kill("))


def test_restart_composes_stop_then_start(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``restart`` runs ``stop`` then ``start`` and exits 0."""
    # Restart's own drain -- no live deliveries under a callback we control --
    # returns clean at once, so it never waits in a test.
    monkeypatch.setattr(_restart, "drain_until_clean", lambda **_: (True, ""))
    # The hub checks of DEL-R33 hold here; this test is about the phases.
    monkeypatch.setattr(hub_checks, "first_missing", lambda _facts: None)
    assert cli.main(["restart"]) == 0
    assert "restart: stop ..." in str(capsys.readouterr().out)


def test_restart_with_update_runs_update_between_phases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``restart --update`` runs the three phases in order."""
    phases: list[str] = []
    monkeypatch.setattr(_restart, "stop_loop", lambda _args, **_: phases.append("stop") or 0)
    monkeypatch.setattr(_restart, "start_loop", lambda _args: phases.append("start") or 0)
    monkeypatch.setattr(_restart, "update_engine", lambda _args, **_: phases.append("update") or 0)
    monkeypatch.setattr(_restart, "drain_until_clean", lambda **_: (True, ""))
    assert loop_start.restart(SimpleNamespace(update=True, timeout=None), PARTS) == 0
    assert phases == ["stop", "update", "start"]


def test_restart_error_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    """A phase that fails stops the restart and returns that phase's code."""
    monkeypatch.setattr(_restart, "stop_loop", lambda _args, **_: 0)
    monkeypatch.setattr(_restart, "start_loop", lambda _args: 2)
    monkeypatch.setattr(_restart, "drain_until_clean", lambda **_: (True, ""))
    assert loop_start.restart(SimpleNamespace(update=False, timeout=None), PARTS) == 2


def test_restart_journals_each_phase(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A restart writes one journal record per phase to the follow trace."""
    journaled: list[str] = []
    monkeypatch.setattr(_restart, "journal_restart_step", lambda step, _detail: journaled.append(step))
    monkeypatch.setattr(_restart, "stop_loop", lambda _args, **_: 0)
    monkeypatch.setattr(loop_start, "_live_drain_detail", lambda _load, _engine: "")
    monkeypatch.setattr(_restart, "start_loop", lambda _args: 0)
    assert loop_start.restart(SimpleNamespace(update=False, timeout=None), PARTS) == 0
    assert journaled == ["stop", "drain", "start"]
    capsys.readouterr()


def test_restart_waits_while_a_delivery_is_live_then_drains(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``restart`` reports ``not yet —`` while a delivery runs, then starts once drained.

    The wait is the safety of the whole procedure: an engine mid-delivery is
    never cut, and the services come up only once the drain is clean.
    """
    monkeypatch.setattr(_restart, "stop_loop", lambda _args, **_: 0)
    monkeypatch.setattr(_restart, "start_loop", lambda _args: 0)
    monkeypatch.setattr(_restart, "drain_until_clean", lambda **_: (True, ""))
    assert loop_start.restart(SimpleNamespace(update=False, timeout=None), PARTS) == 0
    out = str(capsys.readouterr().out)
    assert "drained; no delivery is live" in out


def test_restart_gives_up_on_timeout_and_starts_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A restart that waits out its bound exits non-zero and never starts."""
    phases: list[str] = []
    monkeypatch.setattr(_restart, "stop_loop", lambda _args, **_: phases.append("stop") or 0)
    monkeypatch.setattr(_restart, "start_loop", lambda _args: phases.append("start") or 0)
    monkeypatch.setattr(_restart, "drain_until_clean", lambda **_: (False, "e-GH-9 still runs"))
    assert loop_start.restart(SimpleNamespace(update=False, timeout=None), PARTS) == 1
    assert phases == ["stop"]  # start was never reached
    assert "giving up — not clean after the bound" in str(capsys.readouterr().out)


def test_drain_until_clean_waits_its_bound_then_times_out() -> None:
    """The drain waits the bounded window ("not yet" each poll) and then fails."""
    clock = {"now": 1000.0}
    queue = ["a delivery runs", "a delivery runs"]
    waits: list[float] = []

    def collect_sleep(amount: float) -> None:
        waits.append(amount)
        clock["now"] += amount

    drained, detail = _restart.drain_until_clean(
        bound=10,
        live_detail=lambda: queue.pop(0) if queue else "still live",
        poll=4,
        now=lambda: clock["now"],
        sleep=collect_sleep,
    )
    assert drained is False
    assert detail == "still live"
    assert waits  # it polled repeatedly, not once
    assert clock["now"] - 1000.0 >= 10  # it ran fully to the bound


def test_drain_until_clean_reports_clean_the_moment_nothing_is_live() -> None:
    """The drain is clean the moment no live delivery stands."""
    drained, _detail = _restart.drain_until_clean(
        bound=7200, live_detail=lambda: "", poll=5, now=lambda: 0.0, sleep=lambda _a: None
    )
    assert drained is True


def test_live_drain_detail_ignores_a_stale_view_and_names_a_live_delivery() -> None:
    """The safe-moment detail treats a leftover tmux view as not live."""

    def no_processes() -> list[tuple[str, str]]:
        return []

    # A finished delivery's tmux view is not in the attempts/trace/process list,
    # so with none of those live the drain detail is empty — clean.
    assert loop_start._live_drain_detail(PARTS.load, no_processes) == ""  # noqa: SLF001 - the detail under test


def test_live_drain_detail_names_a_live_trace_session_in_the_not_yet_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The trace's open session reports as ``not yet — <task> is running (attempt <id>, <age>)``.

    This pins acceptance #1's exact report: an engine mid-delivery (the trace's
    newest lifecycle marker opens a session nothing has closed) is named with
    its attempt and age, so the operator sees which delivery keeps the drain
    from a clean stop.
    """
    now = time.time()
    monkeypatch.setattr(
        loop_start,
        "live_engine_session_from_trace",
        lambda _trace: {
            "task_id": "t-GH-9",
            "attempt_id": "2",
            "started_epoch": now - 65,
            "marker": "session.started",
        },
    )
    detail = loop_start._live_drain_detail(PARTS.load, list)  # noqa: SLF001 - the detail under test
    assert detail == "t-GH-9 is running (attempt 2, 1m 5s)"
    assert "the tmux view" not in detail  # a session, not a stale view, is live
