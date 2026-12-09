"""The one form everything outside a generation keeps: files, folders, names (GEN-R37).

This module is the single home of the layout the specification gives to what a
generation keeps : the state folder and the config folder of DEL-R28, the log,
the working copies, the marked branches, the labels and the tmux session. Every
generation reads, shows and carries on what another generation left because the
installed ``dev-org`` of every generation uses these same two folders and the
same names (DEL-R28, GEN-R37).

The rule is *one form* : a path or a name is defined here and nowhere else, so
two generations can never drift apart by one of them choosing a different file
or a different branch prefix. The names of the labels already live, once, in
:mod:`dev_org.core.labels` (BOARD-R9) ; this module does not repeat them. The
name of a delivery branch follows GIT-R1, one branch per issue, and the tmux
session the single ``devorg`` session of TMUX-R1.

The layout is moved by ``XDG_STATE_HOME`` and ``XDG_CONFIG_HOME`` (DEL-R28), so
a test and a candidate under test get folders of their own and a candidate's
temporary home is not in the way of the parent's lock (GEN-R31, GEN-R36).
"""

from __future__ import annotations

import os
from pathlib import Path

#: The one tmux session dev-org keeps (TMUX-R1), single ``devorg``, with a
#: window per delivery. A generation never names another session.
TMUX_SESSION = "devorg"

#: The branch form is one branch per issue (GIT-R1/GIT-R2): ``devorg/<n>-<slug>``.
#: The slug is the issue's short form, each word joined with a hyphen. Every
#: generation marks its delivery with this same prefix so a loop of any
#: generation sees another's branch as owned.
BRANCH_PREFIX = "devorg/"


def config_dir() -> Path:
    """The folder dev-org keeps what the operator gave it in (DEL-R28).

    ``XDG_CONFIG_HOME`` moves it when set; otherwise it is
    ``~/.config/dev-org``. Every installed generation uses this same folder.
    """
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg) / "dev-org"
    home = os.environ.get("HOME", "").strip()
    return Path(home) / ".config" / "dev-org" if home else Path(".config") / "dev-org"


def state_dir() -> Path:
    """The folder dev-org keeps what it made in (DEL-R28).

    ``XDG_STATE_HOME`` moves it when set; otherwise it is
    ``~/.local/state/dev-org``. Every installed generation uses this same
    folder, so a generation's ``loop.lock`` is found by another generation and
    a candidate under test, whose ``XDG_STATE_HOME`` points at a temporary
    folder, never collides with the parent's lock.
    """
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    if xdg:
        return Path(xdg) / "dev-org"
    home = os.environ.get("HOME", "").strip()
    return Path(home) / ".local" / "state" / "dev-org" if home else Path(".local") / "state" / "dev-org"


def _root(root: Path | str | None) -> Path:
    """A caller-named folder as a path, or the state folder of DEL-R28.

    A test names a temporary folder as its root so it never touches the
    operator's live state (DEL-R38); without one, the shared state folder is
    the one form every generation uses (GEN-R37).
    """
    return state_dir() if root is None else Path(root)


def loop_lock_path(root: Path | str | None = None) -> Path:
    """The one loop lock: which loop runs, named by process id, start and version."""
    return _root(root) / "loop.lock"


def loop_stop_path(root: Path | str | None = None) -> Path:
    """A request to stop the loop; removed when the loop obeys.

    The marker lives in the state folder, not the config folder (DEL-R28), so a
    stop requested by one generation is seen by the loop of another and each can
    stop the other's loop (GEN-R37).
    """
    return _root(root) / "loop-stop"


def log_dir(root: Path | str | None = None) -> Path:
    """The folder of the log's own files: the kept events while the store is down (LOG-R2)."""
    return _root(root) / "log"


def work_dir(root: Path | str | None = None) -> Path:
    """The folder under which one working copy per delivery is kept (DEL-R28).

    A working copy lies at ``work/<project>/<n>-<slug>/``.
    """
    return _root(root) / "work"


def repos_dir(root: Path | str | None = None) -> Path:
    """The folder under which dev-org's own clones of projects are kept (DEL-R28)."""
    return _root(root) / "repos"


def branch(number: int | str, slug: str) -> str:
    """One issue's one branch (GIT-R1/GIT-R2): ``devorg/<n>-<slug>``.

    The slug is the short name with runs of non-word characters collapsed to
    one hyphen, so ``two decimal prices`` and ``two-decimal-prices`` give the
    same branch. Every generation marks its deliveries with this same form.
    """
    clean = "-".join(_word(part) for part in slug.split() if _word(part))
    return f"{BRANCH_PREFIX}{number}-{clean}"


def _word(part: str) -> str:
    """One slug word: lower-case, non-alphanumeric runs dropped."""
    return "".join(c for c in part.lower() if c.isalnum())


__all__ = [
    "BRANCH_PREFIX",
    "TMUX_SESSION",
    "branch",
    "config_dir",
    "log_dir",
    "loop_lock_path",
    "loop_stop_path",
    "repos_dir",
    "state_dir",
    "work_dir",
]
