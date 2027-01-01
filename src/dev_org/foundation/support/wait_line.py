"""One moving line on stderr while a command waits on a slow source (CLI-R43).

A command that waits on GitHub or on the log store gives no sign that it is
still working, so a slow answer looks like a hang. :class:`WaitLine` draws
``waiting for <what>… 3s`` on one line, redrawn in place, once the wait has
lasted longer than a second. When the wait ends, ``waited for <what> 7s``
takes its place, so the time stays on the screen above the result.

It draws only for a person at a terminal: when the stream is not a terminal,
or the command prints ``--json``, it writes nothing at all, so a pipe or a
file stays byte for byte what it was. The clock and the redraw thread are
seams, so a test drives the line by hand and never sleeps.

It imports only the line-fitting helpers, so the shell and any command may
use it.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Self

from dev_org.foundation.support.text_fit import STANDARD_WIDTH, cut, display_width, view_width

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import TextIO

#: A wait shorter than this draws nothing: a quick answer needs no sign.
SHOW_AFTER = 1.0
#: How often the running line is redrawn.
REDRAW_EVERY = 0.25


def is_terminal(stream: TextIO) -> bool:
    """Whether ``stream`` is a terminal; a closed or odd stream is not."""
    try:
        return bool(stream.isatty())
    except AttributeError, OSError, ValueError:
        return False


def wait_text(what: str, seconds: float, width: int = STANDARD_WIDTH) -> str:
    """The line itself: what is awaited and the whole seconds so far."""
    return _fitted("waiting for ", what, f"… {max(int(seconds), 0)}s", width)


def ending_text(what: str, seconds: float, width: int = STANDARD_WIDTH) -> str:
    """The line a shown wait leaves behind: what was awaited and for how long."""
    return _fitted("waited for ", what, f" {max(int(seconds), 0)}s", width)


def _fitted(before: str, what: str, after: str, width: int) -> str:
    """One line of at most ``width`` columns; only the name is cut, never the time (CLI-R14)."""
    return f"{before}{cut(what, width - len(before) - len(after))}{after}"


class WaitLine:
    """The moving line for one wait, as a context manager.

    ``with WaitLine("the board", stream=sys.stderr):`` runs the body; a
    background thread calls :meth:`tick` until the body ends, and a line that
    was drawn is then replaced by how long the wait took. A caller that passes
    ``threaded=False`` calls :meth:`tick` itself.
    """

    def __init__(
        self,
        what: str,
        *,
        stream: TextIO,
        quiet: bool = False,
        clock: Callable[[], float] = time.monotonic,
        threaded: bool = True,
    ) -> None:
        """Bind the line to its stream; ``quiet`` (``--json``) draws nothing."""
        self._what = what
        self._stream = stream
        self._clock = clock
        self._threaded = threaded
        self._enabled = not quiet and is_terminal(stream)
        self._started = clock()
        self._width = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def __enter__(self) -> Self:
        """Start the clock, and the redraw thread when the line may draw."""
        self._started = self._clock()
        if self._enabled and self._threaded:
            self._thread = threading.Thread(target=self._redraw, daemon=True, name="dev-org-wait-line")
            self._thread.start()
        return self

    def __exit__(self, _exc_type: object, exc: object, _tb: object) -> None:
        """Stop the redraw and say how long the wait took; Ctrl-C ends quietly (CLI-R42)."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=REDRAW_EVERY * 2)
        seconds = self._clock() - self._started
        shown = self._width > 0
        self.clear()
        if shown and not isinstance(exc, KeyboardInterrupt):
            self._write(f"{ending_text(self._what, seconds, view_width(stream=self._stream))}\n")

    def tick(self) -> None:
        """Redraw the line in place, once the wait has passed :data:`SHOW_AFTER`."""
        if not self._enabled:
            return
        seconds = self._clock() - self._started
        if seconds <= SHOW_AFTER:
            return
        text = wait_text(self._what, seconds, view_width(stream=self._stream))
        with self._lock:
            drawn = display_width(text)
            pad = " " * max(self._width - drawn, 0)
            self._write(f"\r{text}{pad}")
            self._width = drawn

    def clear(self) -> None:
        """Erase the line; nothing is written when nothing was drawn."""
        with self._lock:
            if not self._width:
                return
            self._write("\r" + " " * self._width + "\r")
            self._width = 0

    def _redraw(self) -> None:
        """The background loop: one tick per interval until the wait ends."""
        while not self._stop.wait(REDRAW_EVERY):
            self.tick()

    def _write(self, text: str) -> None:
        """Write and flush at once, so the line moves while the body waits."""
        self._stream.write(text)
        self._stream.flush()


__all__ = ["REDRAW_EVERY", "SHOW_AFTER", "WaitLine", "ending_text", "is_terminal", "wait_text"]
