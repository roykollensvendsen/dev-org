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

import argparse
import contextlib
import json
import os
import re
import shutil
import sys
import textwrap
import threading
import time
from typing import TYPE_CHECKING

from dev_org.foundation.policy.owner_only import engine_may_run
from dev_org.foundation.support.profile import hide_store_password
from dev_org.foundation.support.text_fit import colour_allowed, duration
from dev_org.foundation.support.wait_line import WaitLine
from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from typing import TextIO

# The answers that are not results live one layer down, so the loop's services
# can raise them without importing the shell (issue #2229); every command keeps
# reaching them through this module.
Exit = cli_errors.Exit
Code = cli_errors.Code
CliError = cli_errors.CliError
usage = cli_errors.usage
failed = cli_errors.failed
wrong_state = cli_errors.wrong_state
no_such_issue = cli_errors.no_such_issue
unreachable = cli_errors.unreachable
not_allowed = cli_errors.not_allowed
not_built = cli_errors.not_built


#: The code a command exits with when the operator interrupts it (CLI-R42).
#: Not one of the six answers: the six are what a command *did*; this is the
#: shell reporting that the run was cut short by Ctrl-C, as ``128 + SIGINT``.
#: Only the shell boundary (:func:`run`) grants it — a command cannot return it
#: through :func:`checked` — so the six stay the closed set of command answers.
SIGINT_CODE = 128 + 2


def refuse_inside_engine(
    command: str,
    *,
    again: str | None = None,
    reads_only: bool = False,
    environ: Mapping[str, str] | None = None,
) -> None:
    """Refuse a steer or decide command run inside an engine session (exit 4).

    An engine dev-org starts carries the attempt mark in its environment, so a
    ``dev-org`` it runs itself can never steer or decide for the operator. The
    policy's table of command classes says which commands those are (DEL-R23).
    A look or talk command, or ``merge --status`` (``reads_only``), is not touched.
    ``again`` is the command line the refusal tells the operator to run from
    their own terminal; it defaults to the bare command.
    """
    mark = (os.environ if environ is None else environ).get(ATTEMPT_ENV, "")
    if mark and not reads_only and not engine_may_run(command):
        raise cli_errors.engine_refused(command, mark, again=again or f"dev-org {command}", mark=ATTEMPT_ENV)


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
        self._colour = colour_allowed(stream=self._stream, environ=self._environment)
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
        when = duration(elapsed)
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


def waiting(what: str, *, json_output: bool = False, stream: TextIO | None = None) -> WaitLine:
    """The moving line of one slow wait on stderr, as a context manager (CLI-R43).

    ``with waiting("the board", json_output=args.json):`` shows what is awaited
    and the seconds so far once the wait passes a second, on a terminal only,
    then leaves one line saying how long it took. With ``--json`` it writes nothing.
    """
    return WaitLine(what, stream=stream if stream is not None else sys.stderr, quiet=json_output)


def render_error(error: CliError) -> None:
    """The three lines an error may have at most, on stderr (CLI-R7).

    A cause often carries a tool's own output, such as the two lines ``gh``
    prints when GitHub is down; each part is folded onto its one line, so the
    error stays three lines whatever it quotes (issue #4710).
    """
    lines = [f"error: {_one_line(error.message)}"]
    if error.why:
        lines.append(f"  why:  {_one_line(error.why)}")
    if error.next:
        lines.append(f"  next: {_one_line(error.next)}")
    with contextlib.suppress(BrokenPipeError, OSError):
        # stderr is closed too: there is nowhere left to say it.
        print("\n".join(lines), file=sys.stderr, flush=True)  # noqa: T201 - the shell prints


def _one_line(text: str) -> str:
    """``text`` with its line breaks folded and the store's password masked (LOG-R30)."""
    return hide_store_password("; ".join(part.strip() for part in text.splitlines() if part.strip()))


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
        "error": hide_store_password(error.message),
        "why": hide_store_password(error.why) if error.why else error.why,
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
    :data:`SIGINT_CODE` is the whole answer. An error from the machine that the
    command did not catch, such as a missing tool or a refused connection,
    becomes the three lines of :func:`cli_errors.from_os_error` (CLI-R42).
    """
    try:
        code = handler(args)
    except CliError as error:
        render_error(error)
        return error.exit
    except KeyboardInterrupt:
        return SIGINT_CODE
    except BrokenPipeError:
        # A reader closed stdout; main ends the command quietly (CLI-R5).
        raise
    except OSError as escaped:
        answer = cli_errors.from_os_error(escaped)
        render_error(answer)
        return answer.exit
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


#: The widest a help line may be, whatever the terminal (CLI-R14).
HELP_WIDTH = 80


class HelpFormatter(argparse.RawDescriptionHelpFormatter):
    """Help that keeps its written lines and never passes 80 columns (CLI-R14).

    A description or a fixed block keeps its own line breaks, as the raw
    formatter does, but a line that does not fit wraps at the last space
    that fits and goes on under the first character of its text.
    """

    def __init__(self, prog: str) -> None:
        """Take the terminal's width, never more than :data:`HELP_WIDTH`."""
        columns = min(shutil.get_terminal_size((HELP_WIDTH, 24)).columns, HELP_WIDTH)
        super().__init__(prog, width=columns - 2)

    def _fill_text(self, text: str, width: int, indent: str) -> str:
        """Every written line that fits as it stands, every other one wrapped."""
        lines = [_fit(f"{indent}{line}", width + len(indent)) for line in text.splitlines()]
        return "\n".join(lines) + ("\n" if text.endswith("\n") else "")


def _fit(line: str, width: int) -> str:
    """``line`` as it stands when it fits, else wrapped under its own text."""
    if len(line) <= width:
        return line
    text = line.lstrip()
    lead = line[: len(line) - len(text)]
    return "\n".join(textwrap.wrap(text, width, initial_indent=lead, subsequent_indent=lead))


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
    "HELP_WIDTH",
    "SIGINT_CODE",
    "CliError",
    "Code",
    "Exit",
    "HelpFormatter",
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
    "waiting",
    "warning",
    "wrong_state",
]
