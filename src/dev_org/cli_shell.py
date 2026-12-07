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
import os
import re
import sys
from enum import IntEnum, StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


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


def warning(line: str) -> None:
    """A warning, on stderr, starting with ``warning:`` (CLI-R5)."""
    progress(f"warning: {line}")


def hint(line: str) -> None:
    """A hint, on stderr, starting with ``hint:`` (CLI-R5)."""
    progress(f"hint: {line}")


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


def run[A](handler: Callable[[A], int], args: A) -> Exit:
    """Run one command, turning its error into the shell's shape and code."""
    try:
        code = handler(args)
    except CliError as error:
        render_error(error)
        return error.exit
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


def resolve_issue(positional: object, option: object, *, command: str) -> int:
    """The issue number from the positional form or the legacy option (CLI-R1).

    ``deliver 13`` and ``deliver --issue 13`` name the same issue; giving it
    twice, differently, is typed wrongly. Until the old names end (CLI-R33,
    a later slice) both spellings are accepted, and neither is guessed.
    """
    given_positional = None if positional in (None, "") else str(positional)
    given_option = None if option in (None, "") else str(option)
    if given_positional is not None and given_option is not None:
        from_positional = issue_arg(given_positional, command=command)
        from_option = issue_arg(given_option, command=command)
        if from_positional != from_option:
            message = f"{command} was given two different issues"
            raise usage(
                message,
                why=f'"{given_positional}" and "{given_option}" do not name the same issue',
                next_step=f"dev-org {command} --help",
            )
        return from_positional
    return issue_arg(given_positional or given_option, command=command)


def resolve_task(positional: object, legacy: object, *, command: str) -> str:
    """The task id from a positional issue or the legacy ``--task`` (CLI-R1).

    A positional ``13`` or ``#13`` becomes ``t-GH-13``; a ``--task`` value
    passes through unchanged. Giving both, differently, is typed wrongly.
    """
    legacy_text = "" if legacy in (None, "") else str(legacy)
    if positional in (None, ""):
        return legacy_text
    resolved = f"t-GH-{issue_arg(str(positional), command=command)}"
    if legacy_text and legacy_text != resolved:
        message = f"{command} was given two different issues"
        raise usage(
            message,
            why=f'"{positional}" and "--task {legacy_text}" do not name the same issue',
            next_step=f"dev-org {command} --help",
        )
    return resolved


def resolve_text(words: Sequence[str] | None, option: object, *, command: str, noun: str = "text") -> str:
    """The text from the words after the issue, or the legacy ``--text`` (CLI-R1).

    Positional words win, joined as :func:`text_arg` joins them; without
    them the ``--text`` value is taken, and validated the same way.
    """
    positional = " ".join(str(word) for word in (words or [])).strip()
    if positional:
        return text_arg([positional], command=command, noun=noun)
    return text_arg(["" if option in (None, "") else str(option)], command=command, noun=noun)


__all__ = [
    "CliError",
    "Code",
    "Exit",
    "checked",
    "end_on_closed_stdout",
    "failed",
    "hint",
    "issue_arg",
    "no_such_issue",
    "not_allowed",
    "not_built",
    "progress",
    "render_error",
    "resolve_issue",
    "resolve_task",
    "resolve_text",
    "result",
    "run",
    "text_arg",
    "unreachable",
    "usage",
    "warning",
    "wrong_state",
]
