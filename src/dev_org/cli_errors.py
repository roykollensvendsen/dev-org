"""The answers a command gives that are not results: exit codes and the error (CLI-R6, CLI-R7).

The shell helper prints these, but the loop's services raise them too, and
the services sit a layer below the commands. The vocabulary lives here,
beside the services, so a service can say "not allowed" or "unreachable"
without importing the shell above it (issue #2229). :mod:`dev_org.cli_shell`
hands the same names on to every command.
"""

from __future__ import annotations

from enum import IntEnum, StrEnum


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
