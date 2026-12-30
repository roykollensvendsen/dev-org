"""Keep the test suite away from the operator's tmux server (issue #4769).

The operator's work and the loop's views live on one shared tmux server, and
losing it loses every session (issue #330). ``isolate`` points the suite at a
throwaway ``TMUX_TMPDIR`` and clears ``TMUX`` and ``TMUX_PANE``, so a plain
``tmux`` call finds no live server. ``refuse_live_tmux`` is an audit hook that
fails a ``tmux`` call which does not name its own socket with ``-S`` under the
temporary folder (issue #5952), or which runs while ``TMUX`` or ``TMUX_PANE``
is still set (issue #5972), and says which test made it (TMUX-R27).

It is also a pytest plugin, loaded after ``conftest`` imported it, so pytest
must not rewrite it: PYTEST_DONT_REWRITE.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

import pytest

#: The variables a shell inside tmux inherits; tmux takes its socket from
#: ``TMUX`` before ``TMUX_TMPDIR``, so either could lead to the live server.
SESSION_VARIABLES = ("TMUX", "TMUX_PANE")

#: The ``TMUX_TMPDIR`` the operator had before the suite replaced it.
_OPERATORS: list[str | None] = [None]

#: The throwaway folder the suite isolated into, so cleanup can remove it.
_FOLDER: list[str | None] = [None]


def isolate() -> str:
    """Point tmux at a fresh temporary folder and forget the operator's session."""
    _OPERATORS[0] = os.environ.get("TMUX_TMPDIR")
    folder = tempfile.mkdtemp(prefix="devorg-test-tmux-")
    _FOLDER[0] = folder
    os.environ["TMUX_TMPDIR"] = folder
    for name in SESSION_VARIABLES:
        os.environ.pop(name, None)
    return folder


def cleanup() -> None:
    """Remove the throwaway folder so the suite leaves nothing behind (issue #4644)."""
    folder = _FOLDER[0]
    _FOLDER[0] = None
    if folder:
        shutil.rmtree(folder, ignore_errors=True)


atexit.register(cleanup)


def _is_tmux(args: object) -> bool:
    if isinstance(args, (str, bytes, os.PathLike)):
        return Path(os.fsdecode(args).split(" ", 1)[0]).name == "tmux"
    if not isinstance(args, Sequence) or not args:
        return False
    return Path(os.fsdecode(args[0])).name == "tmux"


def _words(args: object) -> list[str]:
    if isinstance(args, (list, tuple)):
        return [os.fsdecode(a) for a in args]
    return os.fsdecode(args).split() if isinstance(args, (str, bytes, os.PathLike)) else []


#: The system's shared temporary folder, where tmux keeps its sockets when
#: ``TMUX_TMPDIR`` is unset, and where tests make short folders for a socket.
_SYSTEM_TMP = Path(os.sep, "tmp")


def operators_folder() -> Path:
    """The folder that holds the operator's own tmux sockets."""
    return Path(_OPERATORS[0] or _SYSTEM_TMP).resolve() / f"tmux-{os.getuid()}"


def _temporary(socket: Path) -> bool:
    """Whether the socket lies in a temporary folder, and not among the operator's sockets.

    The system's folder counts beside the suite's own temporary folder: a
    socket path has a short length limit, so tests make a short folder there.
    """
    roots = (Path(tempfile.gettempdir()).resolve(), _SYSTEM_TMP.resolve())
    inside = any(socket.is_relative_to(root) for root in roots)
    return inside and not socket.is_relative_to(operators_folder())


def _own_socket(words: list[str]) -> bool:
    """Whether the call names, with ``-S``, a socket of the test's own (TMUX-R27).

    A throwaway ``TMUX_TMPDIR`` alone is not enough: tests running side by side
    share it, so a call without ``-S`` could reach another test's server.
    """
    if "-S" not in words[:-1]:
        return False
    socket = Path(words[words.index("-S") + 1])
    return socket.is_absolute() and _temporary(socket.resolve())


def unsafe_call(args: object) -> str | None:
    """Return the tmux command line when it does not name the test's own socket.

    ``tmux -V`` only prints the version and talks to no server, so it passes.
    """
    if not _is_tmux(args):
        return None
    words = _words(args)
    if words[1:] == ["-V"] or _own_socket(words):
        return None
    return " ".join(words)


#: The refusals of the running test, kept so a caller that swallows the error
#: still fails the test when it ends.
REFUSED: list[str] = []


def refusal(line: str) -> str:
    """The message that names the test and the tmux command it was refused."""
    test = os.environ.get("PYTEST_CURRENT_TEST", "a test outside a running test").split(" (")[0]
    return (
        f"{test} ran `{line}` without a socket of its own; it could reach the "
        "operator's or another test's tmux server. Pass -S <socket under tmp_path> (TMUX-R27)"
    )


def session_variable(args: object, env: object) -> str | None:
    """Return the first tmux session variable set for a tmux call, or None.

    A child given no environment inherits the test's own, so that one counts.
    ``tmux -V`` talks to no server, so it passes.
    """
    if not _is_tmux(args) or _words(args)[1:] == ["-V"]:
        return None
    seen = os.environ if env is None else env
    if not isinstance(seen, Mapping):
        return None
    names = {os.fsdecode(name) for name in seen}
    return next((name for name in SESSION_VARIABLES if name in names), None)


def variable_refusal(name: str, args: object) -> str:
    """The message that names the test, the variable left set, and the tmux command."""
    test = os.environ.get("PYTEST_CURRENT_TEST", "a test outside a running test").split(" (")[0]
    return (
        f"{test} ran `{' '.join(_words(args))}` with {name} still set; tmux takes its "
        f"socket from {name} before TMUX_TMPDIR and could reach the operator's server. "
        "Remove TMUX and TMUX_PANE from the environment first (TMUX-R27)"
    )


def _refuse(message: str) -> None:
    REFUSED.append(message)
    raise RuntimeError(message)


def refuse_live_tmux(event: str, hook_args: tuple[object, ...]) -> None:
    """Audit hook: raise when a started process is a tmux call that is not the test's own."""
    if event != "subprocess.Popen":
        return
    name = session_variable(hook_args[1], hook_args[3])
    if name is not None:
        _refuse(variable_refusal(name, hook_args[1]))
    line = unsafe_call(hook_args[1])
    if line is not None:
        _refuse(refusal(line))


@contextmanager
def refused(
    match: str = "without a socket of its own",
) -> Iterator[pytest.ExceptionInfo[RuntimeError]]:
    """Expect the block to make a tmux call the guard refuses, as a test of the guard does."""
    with pytest.raises(RuntimeError, match=match) as found:
        yield found
    REFUSED.clear()


@pytest.fixture(autouse=True)
def _no_tmux_call_without_a_socket() -> Iterator[None]:
    """Fail the test when it made a refused tmux call, even one whose error was swallowed."""
    REFUSED.clear()
    yield
    found = list(REFUSED)
    REFUSED.clear()
    if found:
        pytest.fail(found[0], pytrace=False)
