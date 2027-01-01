"""The transcript pane at the right of a wide delivery window (TMUX-R20, issue #6589).

A delivery window of 120 columns or more gets one second pane, at the right,
running the transcript command; a narrower window has none, and a transcript
pane left from when it was wide is closed. The pane carries the mark
``@devorg_transcript``, so a second pass finds it and never adds another, and
a pane the operator split off is never closed. A tmux refusal is returned as a
diagnostic, never raised (TMUX-R29).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.observe.views.views import windows
from dev_org.core.run.sessions.tmux.names import DEVORG, TmuxResult, as_int, window_target

if TYPE_CHECKING:
    from collections.abc import Callable

#: The pane option that marks a pane as dev-org's transcript pane.
TRANSCRIPT_MARK = "@devorg_transcript"


def fit_transcript_pane(run: Callable[[list[str]], TmuxResult], window_id: str, command: str) -> list[str]:
    """Give one delivery window its transcript pane, or take it away; return diagnostics.

    ``command`` is what the new pane runs. The window's width decides through
    :func:`delivery_layout`; a window whose width cannot be read is left as it is.
    """
    code, out = run(["tmux", "display-message", "-p", "-t", window_target(window_id), "#{window_width}"])
    width = as_int(out.strip()) if code == 0 else None
    if width is None:
        return []
    layout = windows.delivery_layout(width)
    marked = _marked_pane(run, window_id)
    if layout.transcript and marked is None:
        return _open(run, window_id, layout.transcript_width, command)
    if not layout.transcript and marked is not None:
        return _close(run, window_id, marked)
    return []


def _marked_pane(run: Callable[[list[str]], TmuxResult], window_id: str) -> int | None:
    """The index of the window's transcript pane, or None when it has none."""
    fields = f"#{{pane_index}}|#{{{TRANSCRIPT_MARK}}}"
    code, out = run(["tmux", "list-panes", "-t", window_target(window_id), "-F", fields])
    if code != 0:
        return None
    for line in out.splitlines():
        index, _, mark = line.partition("|")
        if mark == "1":
            return as_int(index)
    return None


def _open(run: Callable[[list[str]], TmuxResult], window_id: str, width: int, command: str) -> list[str]:
    """Split a right-hand pane ``width`` columns wide running ``command``, and mark it."""
    split = ["tmux", "split-window", "-h", "-d", "-P", "-F", "#{pane_index}", "-t", window_target(window_id)]
    code, out = run([*split, "-l", str(width), command])
    if code != 0:
        return [f"{DEVORG}: cannot open the transcript pane: {out.strip()}"]
    pane = out.strip()
    code, out = run(
        ["tmux", "set-option", "-p", "-t", f"{window_target(window_id)}.{pane}", TRANSCRIPT_MARK, "1"]
    )
    if code != 0:
        return [f"{DEVORG}: cannot mark the transcript pane: {out.strip()}"]
    return []


def _close(run: Callable[[list[str]], TmuxResult], window_id: str, pane: int) -> list[str]:
    """Close the transcript pane of a window grown too narrow for it."""
    code, out = run(["tmux", "kill-pane", "-t", f"{window_target(window_id)}.{pane}"])
    if code != 0:
        return [f"{DEVORG}: cannot close the transcript pane: {out.strip()}"]
    return []
