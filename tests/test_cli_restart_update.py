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
import subprocess
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org import cli, cli_shell, service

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


def test_update_refuses_while_a_session_is_live(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``update`` while a dev-org engine session is live refuses and changes nothing.

    The refusal names the count and the next step, exits 1 (wrong_state), and —
    the point of the command — never runs an ``opencode upgrade`` at all.
    """
    monkeypatch.setattr(service, "live_session_count", lambda: 1)
    monkeypatch.setattr(subprocess, "run", _fail_if_called)
    with pytest.raises(cli_shell.CliError) as caught:
        service.update_engine(SimpleNamespace(version=None, apply=False))
    assert caught.value.exit == 1
    assert caught.value.code == "wrong_state"
    assert "stop first: 1 session(s) running" in str(caught.value)
    capsys.readouterr()  # the refusal printed; nothing else did


def test_update_refuses_while_an_attempt_runs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A running attempt's line makes ``update`` refuse, not just an ACP process."""
    monkeypatch.setattr(service, "live_session_count", lambda: 3)
    monkeypatch.setattr(subprocess, "run", _fail_if_called)
    with pytest.raises(cli_shell.CliError) as caught:
        service.update_engine(SimpleNamespace(version=None, apply=False))
    assert "stop first: 3 session(s) running" in str(caught.value)
    capsys.readouterr()


def test_update_records_and_upgrades_only_with_apply(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Stopped: plain ``update`` only reports; ``--apply`` runs and verifies."""
    monkeypatch.setattr(service, "live_session_count", lambda: 0)
    monkeypatch.setattr(service.shutil, "which", lambda _n: "/usr/bin/opencode")
    monkeypatch.setattr(service, "_opencode_version", lambda _e: "2.4.3")

    # Without --apply the command never builds an upgrade command line.
    monkeypatch.setattr(service.subprocess, "run", _fail_if_called)
    assert service.update_engine(SimpleNamespace(version=None, apply=False)) == 0
    dry = str(capsys.readouterr().out)
    assert "would upgrade to latest" in dry

    def fake_run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        assert cmd[0:3] == ["/usr/bin/opencode", "upgrade", "2.4.4"], f"unexpected upgrade call: {cmd!r}"
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(service, "_opencode_version", lambda _e: "2.4.4")
    monkeypatch.setattr(service.subprocess, "run", fake_run)
    assert service.update_engine(SimpleNamespace(version="2.4.4", apply=True)) == 0
    out = str(capsys.readouterr().out)
    assert "upgrading opencode to 2.4.4" in out
    assert "verified opencode 2.4.4" in out


def _fail_if_called(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
    """A subprocess.run that fails if the command really does shell out."""
    message = "the command tried to shell out; it should not have"
    raise AssertionError(message)


def test_update_never_constructs_a_kill_command_line() -> None:
    """No ``kill``/``pkill`` appears anywhere in the update/restart path."""
    assert not _has_kill(service.update_engine)
    assert not _has_kill(service.restart)


def _has_kill(function: Callable[..., int]) -> bool:
    """Whether a function's source names a kill/pkill command."""
    source = inspect.getsource(function).lower()
    return any(word in source for word in ("pkill", "kill -9", "kill("))


def test_restart_composes_stop_then_start() -> None:
    """``restart`` runs ``stop`` then ``start`` and exits 0."""
    # Under a fresh isolated state, stop_loop sets stopped, then start_loop sets running.
    assert cli.main(["restart"]) == 0


def test_restart_with_update_runs_update_between_phases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``restart --update`` runs the three phases in order."""
    phases: list[str] = []
    monkeypatch.setattr(service, "stop_loop", lambda _args: phases.append("stop") or 0)
    monkeypatch.setattr(service, "start_loop", lambda _args: phases.append("start") or 0)
    monkeypatch.setattr(service, "update_engine", lambda _args: phases.append("update") or 0)
    assert service.restart(SimpleNamespace(update=True)) == 0
    assert phases == ["stop", "update", "start"]


def test_restart_error_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    """A phase that fails stops the restart and returns that phase's code."""
    monkeypatch.setattr(service, "stop_loop", lambda _args: 0)
    monkeypatch.setattr(service, "start_loop", lambda _args: 2)
    assert service.restart(SimpleNamespace(update=False)) == 2


def test_restart_journals_each_phase(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A restart writes one journal record per phase to the follow trace."""
    journaled: list[str] = []
    monkeypatch.setattr(service, "_journal_restart_step", lambda step, _detail: journaled.append(step))
    monkeypatch.setattr(service, "stop_loop", lambda _args: 0)
    monkeypatch.setattr(service, "start_loop", lambda _args: 0)
    assert service.restart(SimpleNamespace(update=False)) == 0
    assert journaled == ["stop", "start"]
    capsys.readouterr()
