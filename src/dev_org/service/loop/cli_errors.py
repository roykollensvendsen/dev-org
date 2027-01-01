"""The answers a command gives that are not results: codes and errors (CLI-R6, CLI-R7).

One closed set of exit codes, the ``--json`` code names, and the error that
carries at most three lines. The loop's services raise these and the shell
(:mod:`dev_org.entries.cli.cli_shell`) prints them, so the services hand the answer back
to their caller without importing the shell above them (issue #2229).
"""

from __future__ import annotations

from enum import IntEnum, StrEnum
from urllib.error import URLError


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


def read_refused(what: str, *, level: str, reason: str, allow: str) -> CliError:
    """A read the access check refused (CLI-R8, exit 4), told apart from nothing and unreadable.

    ``level`` is the access level that refused it (the caller's identity, or
    the project scope), named on the ``why:`` line with ``reason``; ``allow``
    is the ``next:`` line, the one thing that would let the read through.
    The label is short, so the ``why:`` line keeps within 80 columns (CLI-R14).
    """
    return not_allowed(f"you may not read {what}", why=f"{level} check: {reason}", next_step=allow)


def engine_refused(command: str, attempt: str, *, again: str, mark: str) -> CliError:
    """A steer or decide command run inside an engine session (DEL-R23, exit 4).

    ``mark`` is the name of the environment variable that carried ``attempt``,
    so the reader sees why this shell counts as an engine's. ``again`` is the
    command line the operator runs instead, from their own terminal, so the
    ``next:`` line is accepted as printed (CLI-R44).
    """
    return not_allowed(
        f"not allowed: attempt {attempt} may not {command}",
        why=f"{mark} set: an engine may not steer or decide for the operator",
        next_step=f"run {again} from your own terminal",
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


def from_os_error(error: OSError) -> CliError:
    """The three lines for an error from the machine that no command caught (CLI-R42).

    A tool that is not installed is exit 1, with the step to install it; a
    connection that failed or timed out is a source that cannot be reached,
    exit 3. Anything else the machine refused is exit 1, never a traceback.
    """
    cause = error.strerror or str(error) or type(error).__name__
    if isinstance(error, FileNotFoundError) and error.filename:
        tool = str(error.filename)
        return failed(
            f'"{tool}" is not installed here', why=cause, next_step=f"install {tool}, then run it again"
        )
    if isinstance(error, ConnectionError | TimeoutError | URLError):
        return unreachable(
            "a source this command needs cannot be reached", why=cause, next_step="dev-org doctor"
        )
    return failed("the machine refused what this command asked", why=cause, next_step="dev-org doctor")


def log_unreadable() -> CliError:
    """The one answer when the durable log cannot be read (CLI-R18, exit 3).

    Every command that needs the log says the same three lines, so "could not
    be read" never looks like "there is nothing" (CLI-R8).
    """
    return unreachable(
        "the log cannot be read",
        why="the durable log store is unreachable",
        next_step="dev-org doctor",
    )
