"""dev-org's tidy-up changes only the tmux windows it marked (TMUX-R25, issue #6193).

The operator works in the same tmux server as dev-org. A window the operator
opens in the ``devorg`` session carries no ``@devorg`` mark, so the loop's
tidy-up must leave its name, index and options alone, while a marked delivery
window whose delivery is over is still closed. The test runs the tidy-up on a
tmux server it started itself (``-S`` and a throwaway ``TMUX_TMPDIR``), checks
the target of every tmux call before it runs, and lists each call that would
reach something without the mark.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from dev_org.core.run.sessions.tmux import OWNED_MARK, TmuxSessions

#: One tmux call on the private server: the command in, its code and output back.
Runner = Callable[[list[str]], tuple[int, str]]

#: The issue whose delivery is over, so its window must close.
_ENDED = 4201

#: The flags whose value names a session or window.
_TARGET_FLAGS = ("-t", "-s")

#: The tmux commands that only read. A read changes nothing, so it must stay
#: inside the marked ``devorg`` session; it may look at the operator's window
#: to learn that the window is not dev-org's.
_READS = frozenset({"has-session", "show-options", "list-windows", "display-message"})

#: A target that names one window by its id, as ``devorg:@3`` or ``@3.0``.
_WINDOW_ID = re.compile(r"(?:^|:)(@\d+)")

#: A target that names one index of the session, as ``=devorg:7``.
_WINDOW_INDEX = re.compile(r":(\d+)$")


@pytest.fixture
def private_tmux() -> Iterator[Runner]:
    """A tmux server this test started itself; every call names its socket with ``-S``.

    The socket sits in a short folder of its own under ``/tmp``, since a
    deep ``tmp_path`` can pass the length a socket's path may have.
    """
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    socket_dir = Path(tempfile.mkdtemp(prefix="om-", dir="/tmp"))
    socket = str(socket_dir / "own.sock")
    env = {**os.environ, "TMUX_TMPDIR": str(socket_dir)}
    env.pop("TMUX", None)
    env.pop("TMUX_PANE", None)

    def run(command: list[str]) -> tuple[int, str]:
        done = subprocess.run(
            ["tmux", "-S", socket, *command[1:]], capture_output=True, text=True, env=env, check=False
        )
        return done.returncode, done.stdout + done.stderr

    code, out = run(["tmux", "new-session", "-d", "-s", "probe", "-n", "x"])
    if code != 0:
        pytest.skip(f"cannot start a private tmux server: {out.strip()}")
    yield run
    # The server is this test's own, on its own socket: never the operator's.
    run(["tmux", "kill-server"])
    shutil.rmtree(socket_dir, ignore_errors=True)


class _MarkWatch:
    """A runner that checks each call's target carries ``@devorg`` before it runs."""

    def __init__(self, run: Runner) -> None:
        """Watch calls made through ``run``; windows dev-org makes count as its own."""
        self._run = run
        self.unmarked: list[list[str]] = []
        self._made: set[str] = set()

    def __call__(self, command: list[str]) -> tuple[int, str]:
        """Note the call when a target lacks the mark, then run it."""
        targets = _targets(command)
        check = self._in_session if command[1] in _READS else self._marked
        if not targets or not all(check(target) for target in targets):
            self.unmarked.append(command)
        code, out = self._run(command)
        if code == 0 and "new-window" in command:
            self._made.add(out.strip())
        return code, out

    def _in_session(self, target: str) -> bool:
        """Whether a read stays inside the ``devorg`` session, which carries ``@devorg``."""
        return target.lstrip("=").split(":")[0] == "devorg" and self._session_mark()

    def _marked(self, target: str) -> bool:
        """Whether ``target`` is a window or session that carries ``@devorg``."""
        window = _WINDOW_ID.search(target)
        if window is not None:
            return window.group(1) in self._made or self._window_mark(f"devorg:{window.group(1)}")
        index = _WINDOW_INDEX.search(target)
        if index is not None and self._index_taken(index.group(1)):
            return self._window_mark(f"devorg:{index.group(1)}")
        return self._session_mark()

    def _window_mark(self, target: str) -> bool:
        code, out = self._run(["tmux", "show-options", "-w", "-v", "-q", "-t", target, "@devorg"])
        return code == 0 and out.strip() == OWNED_MARK

    def _session_mark(self) -> bool:
        code, out = self._run(["tmux", "show-options", "-v", "-q", "-t", "devorg", "@devorg"])
        return code == 0 and out.strip() == OWNED_MARK

    def _index_taken(self, index: str) -> bool:
        code, out = self._run(["tmux", "list-windows", "-t", "=devorg", "-F", "#{window_index}"])
        return code == 0 and index in out.split()


def _targets(command: list[str]) -> list[str]:
    """Every session or window a tmux command names after ``-t`` or ``-s``."""
    return [command[i + 1] for i, word in enumerate(command[:-1]) if word in _TARGET_FLAGS]


def _operator_window(run: Runner) -> tuple[str, str]:
    """Open a window of the operator's own in ``devorg``; return its id and how it looks."""
    code, window_id = run(
        ["tmux", "new-window", "-d", "-P", "-F", "#{window_id}", "-t", "=devorg", "-n", "mine"]
    )
    assert code == 0, window_id
    window_id = window_id.strip()
    assert run(["tmux", "set-option", "-w", "-t", f"devorg:{window_id}", "@mine", "notes"])[0] == 0
    return window_id, _looks(run, window_id)


def _looks(run: Runner, window_id: str) -> str:
    """A window's name, index and own options, as one text to compare."""
    _, shown = run(
        ["tmux", "display-message", "-p", "-t", f"devorg:{window_id}", "#{window_name}|#{window_index}"]
    )
    _, options = run(["tmux", "show-options", "-w", "-t", f"devorg:{window_id}"])
    return shown.strip() + "\n" + options


def _laid_session(run: Runner) -> TmuxSessions:
    """dev-org's own ``devorg`` session with its frame and one ended delivery's window."""
    service = TmuxSessions(run=run, window_commands={"status": "sleep 60", "loop": "sleep 60"})
    assert service.ensure_devorg_frame() == []
    assert service.ensure_issue_window(_ENDED)[1] == []
    return service


def test_tidy_up_touches_only_what_carries_the_mark(private_tmux: Runner) -> None:
    """The operator's window is left as it was; the ended delivery's window is closed; no call strays."""
    _laid_session(private_tmux)
    window_id, before = _operator_window(private_tmux)
    watch = _MarkWatch(private_tmux)
    _, diagnostics = TmuxSessions(run=watch, window_commands={"status": "sleep 60"}).reconcile([])
    assert diagnostics == []
    assert _looks(private_tmux, window_id) == before
    assert TmuxSessions(run=private_tmux).delivery_window_id(_ENDED) is None
    assert watch.unmarked == [], "calls that reach a window or session without @devorg"


def test_a_fresh_session_never_takes_over_the_operators_window(private_tmux: Runner) -> None:
    """With its role windows gone, the tidy-up makes new ones rather than claim the operator's."""
    _laid_session(private_tmux)
    window_id, before = _operator_window(private_tmux)
    _, listed = private_tmux(["tmux", "list-windows", "-t", "=devorg", "-F", "#{window_id} #{@devorg_view}"])
    roles = [line.split()[0] for line in listed.splitlines() if len(line.split()) > 1]
    assert len(roles) == len(("status", "loop"))
    for role_id in roles:
        assert private_tmux(["tmux", "kill-window", "-t", f"devorg:{role_id}"])[0] == 0
    watch = _MarkWatch(private_tmux)
    TmuxSessions(run=watch).reconcile([])
    assert _looks(private_tmux, window_id) == before
    assert watch.unmarked == []
