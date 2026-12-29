"""The status line of the ``devorg`` session: line 1 of ``dev-org status`` at its left (issue #5614).

Only options of the one ``devorg`` session are written, never a global one
and never another session's (TMUX-R7). The session is named exactly
(``=devorg:``), because tmux otherwise takes a name's first letters for the
name, and ``devorg-t-GH-13`` would answer to ``devorg``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.tmux.names import DEVORG
from dev_org.core.views import windows

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.tmux.names import TmuxResult

    Run = Callable[[list[str]], TmuxResult]

#: The ``devorg`` session by its exact name, as an option command's target.
_SESSION = f"={DEVORG}:"

#: What makes tmux draw the head: the line is on, and its left part is the
#: head and one space. tmux cuts the left part at 10 cells unless told
#: otherwise, and the head is never cut (TMUX-R5).
_SHOWS_HEAD = {
    "status": "on",
    "status-left": "#{@devorg_head} ",
    "status-left-length": "1000",
}


def install_status_line(run: Run, head: str) -> list[str]:
    """Show ``head`` at the left of the ``devorg`` session's status line; return diagnostics.

    Control characters in the head are drawn as ``?`` and every ``#`` is
    doubled, so tmux draws the words and never reads them as a format
    (TMUX-R7). An option that already holds its value is not written again.
    """
    options = {"@devorg_head": windows.doubled(windows.clean_text(head)), **_SHOWS_HEAD}
    diagnostics: list[str] = []
    for key, value in options.items():
        diagnostics.extend(_set_when_changed(run, key, value))
    return diagnostics


def _set_when_changed(run: Run, key: str, value: str) -> list[str]:
    """Write one session option unless the session already holds ``value``; return diagnostics."""
    code, out = run(["tmux", "show-options", "-v", "-q", "-t", _SESSION, key])
    if code == 0 and out.removesuffix("\n") == value:
        return []
    code, out = run(["tmux", "set-option", "-t", _SESSION, key, value])
    if code != 0:
        return [f"{DEVORG}: cannot set {key}: {out.strip()}"]
    return []


__all__ = ["install_status_line"]
