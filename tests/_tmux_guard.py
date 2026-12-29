"""Keep the test suite away from the operator's tmux server (issue #4769).

The operator's work and the loop's views live on one shared tmux server, and
losing it loses every session (issue #330). ``isolate`` points the suite at a
throwaway ``TMUX_TMPDIR`` and clears ``TMUX``, so a plain ``tmux`` call finds
no live server. ``refuse_live_tmux`` is an audit hook that refuses a ``tmux``
call which does not name its own socket with ``-S`` (TMUX-R27, issue #5764):
the throwaway folder alone leans on the environment to stay away from the
operator's server. Each refusal is kept with the test that made it, so the
``_tmux_socket_guard`` plugin fails that test even when the code under test
swallowed the error.
"""

from __future__ import annotations

import atexit
import os
import shlex
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

#: The ``TMUX_TMPDIR`` the operator had before the suite replaced it.
_OPERATORS: list[str | None] = [None]

#: The throwaway folder the suite isolated into, so cleanup can remove it.
_FOLDER: list[str | None] = [None]

#: Each refusal as (test, command), until the test's check takes it.
_REFUSED: list[tuple[str, str]] = []


def isolate() -> str:
    """Point tmux at a fresh temporary folder and forget the operator's session."""
    _OPERATORS[0] = os.environ.get("TMUX_TMPDIR")
    folder = tempfile.mkdtemp(prefix="devorg-test-tmux-")
    _FOLDER[0] = folder
    os.environ["TMUX_TMPDIR"] = folder
    os.environ.pop("TMUX", None)
    return folder


def cleanup() -> None:
    """Remove the throwaway folder so the suite leaves nothing behind (issue #4644)."""
    folder = _FOLDER[0]
    _FOLDER[0] = None
    if folder:
        shutil.rmtree(folder, ignore_errors=True)


atexit.register(cleanup)


def _words(args: object) -> list[str]:
    """The started command as words."""
    if isinstance(args, (str, bytes, os.PathLike)):
        line = os.fsdecode(args)
        try:
            return shlex.split(line)
        except ValueError:
            return line.split()
    if isinstance(args, Sequence):
        return [os.fsdecode(word) for word in args]
    return []


def _names_a_socket(words: list[str]) -> bool:
    """Whether the call names a socket with ``-S``, or only asks tmux its version.

    ``tmux -V`` prints the version and exits without opening any socket.
    """
    return words[1:] == ["-V"] or any(word.startswith("-S") for word in words[1:])


def _is_stand_in(program: str, env: Mapping[str, str] | None) -> bool:
    """Whether ``program`` is a test's own ``tmux`` under the temporary folder, not the real one."""
    found = shutil.which(program, path=(os.environ if env is None else env).get("PATH"))
    return found is not None and Path(found).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())


def unsafe_call(args: object, env: Mapping[str, str] | None = None) -> str | None:
    """Return the tmux command line when it names no socket of its own with ``-S`` (TMUX-R27).

    A stand-in ``tmux`` that a test wrote under its temporary folder passes: it
    is the test's own program, which names the socket itself.
    """
    words = _words(args)
    if not words or Path(words[0]).name != "tmux" or _names_a_socket(words):
        return None
    return None if _is_stand_in(words[0], env) else " ".join(words)


def current_test() -> str:
    """The node id of the test running now, as pytest names it, or empty between tests."""
    return os.environ.get("PYTEST_CURRENT_TEST", "").rsplit(" (", 1)[0]


def take_refusals(nodeid: str) -> list[str]:
    """The tmux commands refused while ``nodeid`` ran, removed from the record."""
    mine = [command for test, command in _REFUSED if test == nodeid]
    _REFUSED[:] = [entry for entry in _REFUSED if entry[0] != nodeid]
    return mine


def refuse_live_tmux(event: str, hook_args: tuple[object, ...]) -> None:
    """Audit hook: raise when a started tmux call names no socket of its own (issue #5764)."""
    if event != "subprocess.Popen":
        return
    env = hook_args[3]
    line = unsafe_call(hook_args[1], env if isinstance(env, Mapping) else None)
    if line is None:
        return
    test = current_test()
    _REFUSED.append((test, line))
    message = (
        f"{test or 'a test'} ran `{line}` without a socket of its own; it could reach the "
        "operator's tmux server. Name a socket under tmp_path with -S in every tmux call"
    )
    raise RuntimeError(message)
