"""Keep the test suite away from the operator's tmux server (issue #4769).

The operator's work and the loop's views live on one shared tmux server, and
losing it loses every session (issue #330). ``isolate`` points the suite at a
throwaway ``TMUX_TMPDIR`` and clears ``TMUX``, so a plain ``tmux`` call finds
no live server. ``refuse_live_tmux`` is an audit hook that fails a ``tmux``
call which names neither its own socket (``-S``) nor a throwaway folder.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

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
    os.environ.pop("TMUX", None)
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


def _safe_folder(env: Mapping[str, str] | None) -> bool:
    folder = (os.environ if env is None else env).get("TMUX_TMPDIR")
    if not folder or folder == _OPERATORS[0]:
        return False
    place = Path(folder).resolve()
    # A short folder of a test's own under /tmp keeps a socket path within
    # tmux's limit (issue #5412); /tmp itself is where the operator's server is.
    machine_tmp = (Path("/") / "tmp").resolve()
    if place != machine_tmp and place.is_relative_to(machine_tmp):
        return True
    return place.is_relative_to(Path(tempfile.gettempdir()).resolve())


def unsafe_call(args: object, env: Mapping[str, str] | None) -> str | None:
    """Return the tmux command line when it could reach the operator's server."""
    if not _is_tmux(args):
        return None
    words = [os.fsdecode(a) for a in args] if isinstance(args, (list, tuple)) else [str(args)]
    if "-S" in words or _safe_folder(env):
        return None
    return " ".join(words)


def refuse_live_tmux(event: str, hook_args: tuple[object, ...]) -> None:
    """Audit hook: raise when a started process is a tmux call that is not the test's own."""
    if event != "subprocess.Popen":
        return
    _executable, args, _cwd, env = hook_args
    line = unsafe_call(args, env if isinstance(env, Mapping) else None)
    if line is not None:
        message = (
            f"this test ran `{line}` without a socket of its own; it could reach the "
            "operator's tmux server. Pass -S <tmp_path socket> or a TMUX_TMPDIR under tmp_path"
        )
        raise RuntimeError(message)
