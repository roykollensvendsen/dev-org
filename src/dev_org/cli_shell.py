"""The shell every dev-org command prints through (CLI-R1, CLI-R5-CLI-R8).

One grammar, two streams, one closed set of exit codes and one error shape.
A command module returns an :class:`Exit`, writes results with
:func:`result`, and raises :class:`CliError` for every answer that is not a
result. :func:`run` turns that error into the three lines of CLI-R7 and its
exit code, so no command repeats the shape or invents a code of its own.

Nothing here knows the organisation: this module is the surface, and both
the command modules and the composition root may import it without a cycle.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import threading
import time
from enum import IntEnum, StrEnum
from typing import TYPE_CHECKING

from dev_org import cli_view
from dev_org.agents.protocol import ATTEMPT_ENV

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from typing import TextIO


class Exit(IntEnum):
    """The six exit codes of CLI-R6, and nothing else.

    ``OK`` also means a true "there is nothing"; a command that found nothing
    is not a failure.
    """

    OK = 0
    FAILED = 1
    USAGE = 2
    UNREACHABLE = 3
    NOT_ALLOWED = 4
    NOT_BUILT = 5


#: The code a command exits with when the operator interrupts it (CLI-R42).
#: Not one of the six answers: the six are what a command *did*; this is the
#: shell reporting that the run was cut short by Ctrl-C, as ``128 + SIGINT``.
#: Only the shell boundary (:func:`run`) grants it — a command cannot return it
#: through :func:`checked` — so the six stay the closed set of command answers.
SIGINT_CODE = 128 + 2


class Code(StrEnum):
    """The ``code`` an error carries with ``--json`` (CLI-R6, CLI-E22)."""

    FAILED = "failed"
    WRONG_STATE = "wrong_state"
    NO_SUCH_ISSUE = "no_such_issue"
    USAGE = "usage"
    UNREACHABLE = "unreachable"
    NOT_ALLOWED = "not_allowed"
    NOT_BUILT = "not_built"


class CliError(Exception):
    """An answer that is not a result: an error, at most three lines.

    ``message`` is the ``error:`` line, ``why`` the cause when it is known,
    and ``next`` one step the operator can take (CLI-R7). ``exit`` is one of
    the six codes and ``code`` is its ``--json`` name.
    """

    def __init__(
        self,
        message: str,
        *,
        why: str | None = None,
        next_step: str | None = None,
        exit_code: Exit = Exit.FAILED,
        code: Code = Code.FAILED,
    ) -> None:
        """Keep the three lines and the two code names of one answer."""
        super().__init__(message)
        self.message = message
        self.why = why
        self.next = next_step
        self.exit = Exit(exit_code)
        self.code = Code(code)


def usage(message: str, *, why: str | None = None, next_step: str | None = None) -> CliError:
    """The command was typed wrongly (exit 2)."""
    return CliError(message, why=why, next_step=next_step, exit_code=Exit.USAGE, code=Code.USAGE)


def failed(
    message: str,
    *,
    why: str | None = None,
    next_step: str | None = None,
    code: Code = Code.FAILED,
) -> CliError:
    """It was tried and it failed (exit 1)."""
    return CliError(message, why=why, next_step=next_step, exit_code=Exit.FAILED, code=code)


def wrong_state(message: str, *, why: str | None = None, next_step: str | None = None) -> CliError:
    """Allowed, but not possible in the present state (CLI-R28, exit 1)."""
    return failed(message, why=why, next_step=next_step, code=Code.WRONG_STATE)


def no_such_issue(message: str, *, why: str | None = None, next_step: str | None = None) -> CliError:
    """The issue asked for does not exist (exit 1)."""
    return failed(message, why=why, next_step=next_step, code=Code.NO_SUCH_ISSUE)


def unreachable(message: str, *, why: str | None = None, next_step: str | None = None) -> CliError:
    """Something this command needs cannot be reached (exit 3)."""
    return CliError(message, why=why, next_step=next_step, exit_code=Exit.UNREACHABLE, code=Code.UNREACHABLE)


def not_allowed(message: str, *, why: str | None = None, next_step: str | None = None) -> CliError:
    """You may not do this here (exit 4)."""
    return CliError(message, why=why, next_step=next_step, exit_code=Exit.NOT_ALLOWED, code=Code.NOT_ALLOWED)


#: The commands that decide for the operator: approve a split, answer a
#: question, steer a live session, merge a pull request (DEL-R23, issue #1252).
DECIDING_COMMANDS = frozenset({"approve", "answer", "steer", "merge"})


def refuse_inside_engine(
    command: str, *, reads_only: bool = False, environ: Mapping[str, str] | None = None
) -> None:
    """Refuse a deciding command run inside an engine session (exit 4).

    An engine dev-org starts carries the attempt mark in its environment, so a
    ``dev-org`` it runs itself can never approve, answer, steer or merge for
    the operator. A read-only command, or ``merge --status`` (``reads_only``),
    is not touched.
    """
    mark = (os.environ if environ is None else environ).get(ATTEMPT_ENV, "")
    if command in DECIDING_COMMANDS and mark and not reads_only:
        refused = f"dev-org {command} is refused inside an engine session (attempt {mark})."
        raise not_allowed(
            refused,
            why="An engine may not decide for the operator (DEL-R23).",
            next_step="Leave the decision to the operator; report it in the delivery instead.",
        )


def not_built(command: str) -> CliError:
    """A command the specification names and the product lacks (CLI-R32, exit 5)."""
    return CliError(
        f'"{command}" is not built yet',
        why="the specification names it; this generation does not have it",
        next_step="dev-org --help",
        exit_code=Exit.NOT_BUILT,
        code=Code.NOT_BUILT,
    )


def result(line: str = "") -> None:
    """One result line, on stdout (CLI-R5).

    Flushed as it is written: a reader that closed the pipe early must end
    the command at once, through the ``BrokenPipeError`` :func:`run`'s caller
    handles, rather than at interpreter shutdown where it cannot be caught.
    """
    print(line, file=sys.stdout, flush=True)  # noqa: T201 - the shell is where printing lives


def progress(line: str) -> None:
    """A progress line, on stderr: it is not part of the result (CLI-R5)."""
    print(line, file=sys.stderr, flush=True)  # noqa: T201 - the shell is where printing lives


#: The braille rotation of the shared spinner: calm, and visually distinct from
#: a line of text. One frame per item; the animation walks the list in order.
_SPIN_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
#: The dim-cyan the spinner wears on a terminal that supports colour.
_SPIN_COLOUR = "2;36"


def warning(line: str) -> None:
    """A warning, on stderr, starting with ``warning:`` (CLI-R5)."""
    progress(f"warning: {line}")


def hint(line: str) -> None:
    """A hint, on stderr, starting with ``hint:`` (CLI-R5)."""
    progress(f"hint: {line}")


class Spinner:
    r"""One live waiting line on stderr: a braille rotation, a message, a timer.

    The one shared indicator that a waiting command is not a dead one: a
    waiting phase shows visible motion and how long it has waited, so a slow
    command is not confused with a hung one. It is a context manager —
    ``with spinner(...)`` — and on ``done()`` (or at the end of the ``with``
    block) it clears its line and prints ``… done in <elapsed>``, so the
    duration is journaled rather than guessed.

    The indicator is progress, never part of the result (CLI-R5): it is
    written to stderr, with a ``\\r`` so it rewrites one line in place. When
    the stream is not a terminal there are no frames, no colour and no timer
    at all — a pipe stays byte-identical to a run with no spinner. The clock
    and the interval are injectable so a test runs without real waiting.
    """

    def __init__(  # noqa: PLR0913 - one keyword per seam a test hands the spinner
        self,
        message: str,
        *,
        stream: TextIO | None = None,
        environ: dict[str, str] | None = None,
        interval: float = 0.2,
        clock: Callable[[], float] | None = None,
        frames: Sequence[str] = _SPIN_FRAMES,
        threaded: bool = True,
    ) -> None:
        """Bind the spinner to a stream, an interval and an injectable clock.

        ``threaded`` starts the animation on a background thread so the caller's
        own blocking wait just runs; a caller that already drives its own loop
        (such as ``follow --watch``, which rewrites its result lines on the very
        stream the spinner shares) passes ``threaded=False`` and calls
        :meth:`pulse` and :meth:`clear` by hand, so the spinner and the result
        lines never race.
        """
        self._message = message
        self._stream = stream if stream is not None else sys.stderr
        self._interval = max(interval, 0.0)
        self._clock = clock or time.monotonic
        self._frames = tuple(frames)
        self._frame_index = 0
        self._started = self._clock()
        self._thread: threading.Thread | None = None
        self._done = False
        self._threaded = threaded
        self._environment = environ if environ is not None else os.environ
        self._colour = cli_view.colour_allowed(stream=self._stream, environ=self._environment)
        # The indicator is only for a person at a terminal; a piped stream gets
        # nothing, so ``dev-org … | cat`` stays byte-identical to no spinner.
        # Colour (and with it the escape codes) additionally respect ``NO_COLOR``,
        # so motion survives there even though the colour does not.
        # RULE: a piped or piped-to stream never draws a spinner
        try:
            self._enabled = bool(self._stream.isatty())
        except AttributeError, OSError, ValueError:
            self._enabled = False
        if not self._enabled:
            self._colour = False

    # ------------------------------------------------------------------
    # The context-manager lifecycle
    # ------------------------------------------------------------------

    def __enter__(self) -> Spinner:  # noqa: PYI034 - the thread starts only when enabled, self is still returned
        """Start the animation (a no-op when the stream is not a terminal)."""
        if self._enabled and self._threaded:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="dev-org-spinner")
            self._thread.start()
        return self

    def __exit__(self, _exc_type: object, _exc: object, _tb: object) -> None:
        """End the indicator and journal the elapsed time on the way out."""
        self.done()

    # ------------------------------------------------------------------
    # The animation
    # ------------------------------------------------------------------

    def update(self, message: str | None = None, *, text: str | None = None) -> None:
        """Change the message the spinner shows, at the next frame.

        ``message`` and the keyword ``text`` are aliases, so a caller picks
        whichever reads naturally. Nothing is redrawn here; the running thread
        (or the next hand-driven :meth:`pulse`) picks the new message up, so
        the spinner and the stream stay single-writer.
        """
        next_message = message if message is not None else text
        if next_message is not None:
            self._message = next_message

    def pulse(self) -> None:
        """One frame forward, rewritten in place: frame, message, live timer.

        Hand-driven animation for a caller that coordinates :meth:`clear` and
        :meth:`pulse` around its own result lines; a threaded spinner draws
        this from its background loop instead. A safe no-op when the stream is
        not a terminal.
        """
        if not self._enabled:
            return
        frame = self._frames[self._frame_index % len(self._frames)]
        self._frame_index += 1
        elapsed = self._clock() - self._started
        line = f"{frame} {self._message}… {_elapsed(elapsed)}"
        if self._colour:
            line = f"\033[{_SPIN_COLOUR}m{line}\033[0m"
        self._write(line)

    def clear(self) -> None:
        """Overwrite the spinner line with spaces, so a result line starts clean.

        A no-op when nothing was ever drawn, so ``done()`` and a caller that
        clears before each result line do not write to a pipe.
        """
        if not self._enabled:
            return
        self._write(" " * 60)

    def done(self) -> None:
        """Stop the animation, clear its line, and print ``… done in <elapsed>``.

        Idempotent: called once from ``__exit__`` and once by a caller that
        also wants to name the moment, the second call prints nothing. The
        elapsed time is read from the same injected clock as the wait, so it
        is the duration of the wait, never a guess.
        """
        if self._done:
            return
        self._done = True
        if self._thread is not None:
            self._thread.join(timeout=max(self._interval * 2, 0.05))
        if not self._enabled:
            return
        self.clear()
        self._finish(self._message)

    def _finish(self, message: str) -> None:
        """Print the journaled duration of one finished wait (idempotent by done)."""
        elapsed = self._clock() - self._started
        when = cli_view.duration(elapsed)
        # RULE: a finished wait journals its elapsed time
        self._write(f"… {message} done in {when}")

    def _loop(self) -> None:
        """The background animation: pulse the one line until told to stop."""
        while not self._done:
            self.pulse()
            time.sleep(self._interval)

    def _write(self, line: str) -> None:
        """Write one spinner line ending in a carriage return, flushed at once."""
        self._stream.write(f"\r{line}\r")
        self._stream.flush()


def _elapsed(seconds: float) -> str:
    """A live waiting time in ``M:SS`` (or ``H:MM:SS`` past the hour): ``0:34``."""
    whole = max(int(seconds), 0)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def spinner(  # noqa: PLR0913 - one keyword per seam the helper passes through
    message: str,
    *,
    stream: TextIO | None = None,
    environ: dict[str, str] | None = None,
    interval: float = 0.2,
    clock: Callable[[], float] | None = None,
    frames: Sequence[str] = _SPIN_FRAMES,
    threaded: bool = True,
) -> Spinner:
    """One shared live waiting indicator, as a context manager (CLI-R5).

    ``with spinner("waiting for GH-403…") as s:`` runs the braille rotation
    and a live ``M:SS`` timer on stderr while the body waits; ``s.done()``
    prints ``… done in <elapsed>``. When the stream is not a terminal nothing
    is drawn at all. The same parameters as :class:`Spinner` let a test hand
    it a fake stream, a stepped clock and a small interval.
    """
    return Spinner(
        message,
        stream=stream,
        environ=environ,
        interval=interval,
        clock=clock,
        frames=frames,
        threaded=threaded,
    )


def render_error(error: CliError) -> None:
    """The three lines an error may have at most, on stderr (CLI-R7)."""
    lines = [f"error: {error.message}"]
    if error.why:
        lines.append(f"  why:  {error.why}")
    if error.next:
        lines.append(f"  next: {error.next}")
    with contextlib.suppress(BrokenPipeError, OSError):
        # stderr is closed too: there is nowhere left to say it.
        print("\n".join(lines), file=sys.stderr, flush=True)  # noqa: T201 - the shell prints


def error_object(error: CliError) -> dict[str, object]:
    """One ``dev-org.error.v1`` object (CLI-R35, CLI-E22).

    A command that printed with ``--json`` renders its error as one object on
    stderr instead of the three lines of CLI-R7, carrying the same exit code
    and the same ``code``. The name is shared so every command that handles
    ``--json`` builds the same shape.
    """
    return {
        "schema": "dev-org.error.v1",
        "code": str(error.code),
        "exit": int(error.exit),
        "error": error.message,
        "why": error.why,
        "next": error.next,
    }


def json_error(error: CliError) -> int:
    """Render one error as a ``dev-org.error.v1`` object on stderr, and exit.

    Returns the error's own exit code, so ``--json`` keeps the page's meaning
    (an error is still the same answer, with the same code, in a shape a
    program reads).
    """
    with contextlib.suppress(BrokenPipeError, OSError):
        print(json.dumps(error_object(error), ensure_ascii=False), file=sys.stderr, flush=True)  # noqa: T201
    return int(error.exit)


def json_result(obj: dict[str, object]) -> None:
    """One JSON object on stdout, flushed so a closed reader ends the command."""
    result(json.dumps(obj, ensure_ascii=False, default=str))


def run[A](handler: Callable[[A], int], args: A) -> int:
    """Run one command, turning its error into the shell's shape and code.

    The one boundary every command's answer crosses. It renders a
    :class:`CliError` and returns the error's exit code; any other ``int`` is
    passed through :func:`checked` so the six codes are the only codes a
    command may return. An operator's Ctrl-C (:class:`KeyboardInterrupt`,
    which is not a :class:`CliError`) is not passed through a command at all:
    any long-running command that loops or sleeps is cut short here, quietly,
    with the shell's code 130 (CLI-R42), never a traceback. SIGINT has already
    drawn ``^C`` on the terminal, so there is nothing to print — returning
    :data:`SIGINT_CODE` is the whole answer.
    """
    try:
        code = handler(args)
    except CliError as error:
        render_error(error)
        return error.exit
    except KeyboardInterrupt:
        return SIGINT_CODE
    return checked(code)


def checked(code: int) -> Exit:
    """``code`` as one of the six, or a programming error naming the value."""
    try:
        return Exit(code)
    except ValueError:
        allowed = ", ".join(f"{member.value} {member.name.lower()}" for member in Exit)
        msg = f"a command returned exit code {code!r}; the closed set is {allowed}"
        raise RuntimeError(msg) from None


def end_on_closed_stdout() -> None:
    """Point stdout at the null device so the interpreter's last flush is quiet.

    After a reader such as ``head`` closed the pipe, the command has already
    ended (CLI-R5): without this, the shutdown flush would print an ignored
    exception and change the exit code.
    """
    with contextlib.suppress(OSError, ValueError):
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, sys.stdout.fileno())


_ISSUE = re.compile(r"^#?([1-9][0-9]*)$")
_PLACEHOLDER = re.compile(r"^<[^<>]+>$")


def issue_arg(value: str | None, *, command: str) -> int:
    """The issue number, typed ``13`` or ``#13`` (CLI-R1).

    The parser hands ``#13`` through only when the shell passed it on, which
    in bash means quoting it. Anything else is a wrong form, refused with
    exit code 2.
    """
    typed = "" if value is None else str(value).strip()
    if not typed:
        message = f"{command} needs an issue number"
        why = f'nothing came after "{command}"'
        raise usage(message, why=why, next_step=f"dev-org {command} --help")
    match = _ISSUE.match(typed)
    if match is None:
        message = f'"{typed}" is not an issue number'
        raise usage(
            message,
            why="an issue is typed 13, or #13 in quotes",
            next_step=f"dev-org {command} --help",
        )
    return int(match.group(1))


def text_arg(words: Sequence[str], *, command: str, noun: str = "text") -> str:
    """The text after the issue, joined with one space (CLI-R1).

    Empty text, and text that is exactly a placeholder in angle brackets, is
    refused with exit code 2, so a command copied from help as it stands
    sends nothing.
    """
    text = " ".join(words)
    if not text:
        message = f"{command} needs {noun}"
        raise usage(
            message,
            why="nothing came after the issue",
            next_step=f"dev-org {command} --help",
        )
    if _PLACEHOLDER.match(text):
        message = f'"{text}" is a placeholder, not {noun}'
        raise usage(
            message,
            why="the command was copied as it stands",
            next_step="put your own words between the quotes",
        )
    return text


__all__ = [
    "SIGINT_CODE",
    "CliError",
    "Code",
    "Exit",
    "Spinner",
    "checked",
    "end_on_closed_stdout",
    "error_object",
    "failed",
    "hint",
    "issue_arg",
    "json_error",
    "json_result",
    "no_such_issue",
    "not_allowed",
    "not_built",
    "progress",
    "render_error",
    "result",
    "run",
    "spinner",
    "text_arg",
    "unreachable",
    "usage",
    "warning",
    "wrong_state",
]
