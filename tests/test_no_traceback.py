"""No command ends in a traceback when GitHub cannot be reached (CLI-R42, CLI-R7, issue #4710).

Each command of the command table runs bare, with ``gh`` on the path replaced
by one that always fails the way it does when GitHub is down. Whatever the
command answers, its output holds no ``Traceback``; when it asked ``gh`` and
failed, it says so in at most three lines and exits 3, "cannot reach".
"""

from __future__ import annotations

import contextlib
import io
import os
import pathlib
import shlex
import shutil
import signal
import subprocess
import sys
import time
import traceback
from typing import TYPE_CHECKING

import pytest

from dev_org import checkout_staleness, cli, cli_shell
from dev_org.commands.status import health_gather

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

#: What ``gh`` says when it cannot reach GitHub, and its exit code.
_FAILING_GH = """#!/bin/sh
echo "$@" >> "$(dirname "$0")/calls"
echo "error connecting to api.github.com" >&2
echo "check your internet connection or https://githubstatus.com" >&2
exit 1
"""

#: How long a command may run before the test stops looking. A command that
#: waits (``restart`` draining, a view that keeps reading) has not ended, so it
#: has not ended in a traceback either.
_PATIENCE_SECONDS = 20

#: The folders a command may write to, each a throwaway one of this test's own.
_OWN_FOLDERS = {
    "HOME": "home",
    "DEV_ORG_HOME": "dev-org-home",
    "DEVORG_STATE_DIR": "state",
    "DEVORG_CONFIG_DIR": "config",
    "DEVORG_LOG_DIR": "log",
}


@pytest.fixture
def github_down(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A ``gh`` that always fails, first on the path; returns its call log."""
    place = tmp_path / "bin"
    place.mkdir()
    gh = place / "gh"
    gh.write_text(_FAILING_GH, encoding="utf-8")
    gh.chmod(0o755)
    _tmux_on_its_own_socket(place)
    monkeypatch.setenv("PATH", f"{place}:/usr/bin:/bin")
    for name, folder in _OWN_FOLDERS.items():
        (tmp_path / folder).mkdir()
        monkeypatch.setenv(name, str(tmp_path / folder))
    # `health` fixes the watch's heartbeat path when it is imported.
    monkeypatch.setattr(health_gather, "MERGE_PASS_HEARTBEAT", tmp_path / "config" / "night-watch-heartbeat")
    # `upgrade` fetches the checkout it runs from; pointing the probe at no
    # checkout keeps it from reaching the real GitHub over git (issue #4809).
    monkeypatch.setattr(checkout_staleness, "_checkout_root", lambda: None)
    monkeypatch.delenv("DEVORG_ATTEMPT", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    monkeypatch.chdir(tmp_path)
    with _ends_a_new_tmux_server():
        yield place / "calls"


def _tmux_on_its_own_socket(place: Path) -> None:
    """Put a ``tmux`` first on the path that names the test's socket with ``-S`` (TMUX-R27).

    ``attach`` and ``doctor`` run in this process and call plain ``tmux``; the
    stand-in hands each call to the real tmux on the suite's throwaway socket.
    """
    real = shutil.which("tmux")
    if real is None:
        return
    socket = _tmux_socket()
    socket.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    stand_in = place / "tmux"
    stand_in.write_text(
        f'#!/bin/sh\nexec {shlex.quote(real)} -S {shlex.quote(str(socket))} "$@"\n', encoding="utf-8"
    )
    stand_in.chmod(0o755)


def _tmux_socket() -> Path:
    """The default socket of the suite's throwaway tmux folder."""
    return pathlib.Path(os.environ["TMUX_TMPDIR"]) / f"tmux-{os.getuid()}" / "default"


def _server_pid(socket: Path) -> int | None:
    """The process id of the tmux server that listens on ``socket``, or None.

    The socket file alone says nothing: tmux leaves it behind when its
    server ends, so an earlier test's file would hide this test's server.
    """
    if not socket.exists():
        return None
    command = ["tmux", "-S", str(socket), "display-message", "-p", "#{pid}"]
    shown = subprocess.run(command, check=False, capture_output=True, text=True, timeout=10)
    answer = shown.stdout.strip()
    return int(answer) if shown.returncode == 0 and answer.isdigit() else None


def _wait_until_gone(pid: int) -> None:
    """Wait, at most ten seconds, until process ``pid`` has exited."""
    deadline = time.monotonic() + 10
    while pathlib.Path(f"/proc/{pid}").exists() and time.monotonic() < deadline:
        time.sleep(0.02)


@contextlib.contextmanager
def _ends_a_new_tmux_server() -> Iterator[None]:
    """End the throwaway tmux server a command such as ``attach`` started (issue #5378).

    Only a server that was not there before is ended, through its own socket
    and never by a signal, and the test waits until it has exited (issue #5421).
    """
    socket = _tmux_socket()
    existed = _server_pid(socket) is not None
    yield
    server = None if existed else _server_pid(socket)
    if server is None:
        return
    command = ["tmux", "-S", str(socket), "kill-server"]
    subprocess.run(command, check=False, capture_output=True, timeout=10)
    _wait_until_gone(server)


class _StillRunning(BaseException):
    """The command was still waiting when the test stopped looking (it has not ended)."""


def _stop_looking(_signum: int, _frame: object) -> None:
    raise _StillRunning


def _run(name: str, capsys: pytest.CaptureFixture[str]) -> tuple[int | None, str, str]:
    """Run ``dev-org <name>`` here; an escaped error becomes its traceback, a wait ``None``."""
    previous = signal.signal(signal.SIGALRM, _stop_looking)
    signal.alarm(_PATIENCE_SECONDS)
    code: int | None
    try:
        code = cli.main([name])
    except SystemExit as stop:
        code = stop.code if isinstance(stop.code, int) else 1
    except _StillRunning:
        code = None
    except Exception:  # noqa: BLE001 - the test turns any escape into the traceback a user would see
        sys.stderr.write(traceback.format_exc())
        code = 1
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    out, err = capsys.readouterr()
    return code, out, err


@pytest.mark.parametrize("name", cli.COMMANDS)
def test_no_command_prints_a_traceback_when_github_is_down(
    name: str, github_down: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org <command>`` with a failing ``gh`` never shows a traceback."""
    _code, out, err = _run(name, capsys)
    assert "Traceback" not in out + err, f"dev-org {name} ended in a traceback:\n{err}"
    del github_down


@pytest.mark.parametrize("name", cli.COMMANDS)
def test_a_command_that_cannot_reach_github_says_so_in_three_lines_and_exits_3(
    name: str, github_down: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A command that asked ``gh`` and failed exits 3 with at most three lines."""
    code, _out, err = _run(name, capsys)
    error_lines = [line for line in err.splitlines() if line.strip()]
    ended_in_an_error = any(line.startswith("error:") for line in error_lines)
    if not github_down.exists() or not ended_in_an_error:
        return
    assert code == cli_shell.Exit.UNREACHABLE, f"dev-org {name} exited {code}:\n{err}"
    assert len(error_lines) <= 3, f"dev-org {name} printed {len(error_lines)} lines:\n{err}"


def test_a_cause_of_several_lines_is_folded_onto_its_one_line(capsys: pytest.CaptureFixture[str]) -> None:
    """The two lines ``gh`` prints when GitHub is down stay on the ``why:`` line."""
    cli_shell.render_error(
        cli_shell.unreachable("the board cannot be read", why="error connecting\ncheck it")
    )
    assert capsys.readouterr().err.splitlines() == [
        "error: the board cannot be read",
        "  why:  error connecting; check it",
    ]


@pytest.mark.parametrize(
    ("escaped", "expected"),
    [
        (FileNotFoundError(2, "No such file or directory", "uv"), cli_shell.Exit.FAILED),
        (ConnectionRefusedError(111, "Connection refused"), cli_shell.Exit.UNREACHABLE),
        (TimeoutError("timed out"), cli_shell.Exit.UNREACHABLE),
        (PermissionError(13, "Permission denied"), cli_shell.Exit.FAILED),
    ],
)
def test_an_uncaught_error_from_the_machine_becomes_three_lines_and_its_code(
    escaped: OSError, expected: cli_shell.Exit, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing tool is exit 1 and a connection that failed exit 3, never a traceback."""

    def command(_args: object) -> int:
        raise escaped

    assert cli_shell.run(command, None) == expected
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert len(err.splitlines()) <= 3
