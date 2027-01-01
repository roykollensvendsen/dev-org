"""Which windows of the ``devorg`` session are dev-org's own (TMUX-R25, issue #6193).

The operator may open a window of their own in the ``devorg`` session. It
carries no ``@devorg`` mark, so dev-org never renames, moves or takes it
over. Every window dev-org makes, the session's first one included, gets the
mark at once, so the tidy-up can tell the two apart.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.run.sessions.tmux.names import OWNED_MARK, window_target

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.run.sessions.tmux.names import TmuxResult


def mark_owned(run: Callable[[list[str]], TmuxResult], window_id: str) -> str | None:
    """Give one window dev-org just made its ownership mark; return tmux's refusal, or ``None``."""
    code, out = run(["tmux", "set-window-option", "-t", window_target(window_id), "@devorg", OWNED_MARK])
    return None if code == 0 else out.strip()


def carries_mark(run: Callable[[list[str]], TmuxResult], window_id: str) -> bool:
    """Whether the window itself carries ``@devorg``.

    It is read with ``show-options -w``, never from a ``list-windows`` format:
    there a window without the mark shows the session's ``@devorg`` instead.
    """
    code, out = run(["tmux", "show-options", "-w", "-v", "-q", "-t", window_target(window_id), "@devorg"])
    return code == 0 and out.strip() == OWNED_MARK
