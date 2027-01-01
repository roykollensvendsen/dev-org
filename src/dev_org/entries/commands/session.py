"""The ``session`` command: read one delivery's engine transcript."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from dev_org.entries.cli.cli_shell import CliError, Exit, result, unreachable, usage
from dev_org.service.delivery import session_history_wiring, steer
from dev_org.service.loop.cli_errors import read_refused

if TYPE_CHECKING:
    import argparse


def session(args: argparse.Namespace) -> int:
    """Drill into one delivery's engine session and see its history (#155).

    Reads the engine's own session store read-only and prints the session's
    transcript — the user mandate, the assistant's text, the tool calls — so
    an operator sees the delivery the way the engine experienced it,
    scrollable back. The session id for a task comes from the durable log's
    ``session.started`` event payload (``engine_session_id``, the authoritative
    task -> session mapping); the store is opened read-only, so the engine's
    ACP stdio is never disturbed.

    The read is scoped by identity and project: the caller must present an
    identity and a project (``--actor``, ``--project``, ``--role``,
    ``--org``), and a caller whose project is outside the task's own recorded
    scope is denied. An engine with no transcript surface (a second engine
    that only runs deliveries, not history) reports that explicitly as
    unavailable rather than printing an empty transcript.

    It is a read-only view (section 3): nothing here changes the board, the
    store, or the work. The three answers are told apart (CLI-R8): nothing
    recorded is a line on stdout with exit 0, an unreadable engine is exit 3,
    and a refused caller is exit 4.
    """
    task_id = args.task_id or ""
    attempt_id = args.attempt_id or ""
    if not task_id:
        raise usage("session needs a task", next_step="dev-org session --help")
    # The lookup raises "the log cannot be read" (exit 3) for an unreadable
    # store, so an empty answer below always comes from a log that was read.
    record = steer._session_record_for_task(task_id, attempt_id or None)
    if not record or not record.get("session_id"):
        result(nothing_recorded(task_id, attempt_id))
        return Exit.OK
    # The caller is checked first, so a refused one learns nothing about the engine.
    require_task_scope(args, task_id, record)
    require_transcript_surface(task_id, record)
    print_transcript(cast("str", record["session_id"]))
    return Exit.OK


def nothing_recorded(task_id: str, attempt_id: str) -> str:
    """Say that the task, or the one attempt asked for, has no recorded session."""
    suffix = f" attempt {attempt_id} for" if attempt_id else "for"
    return f"no engine session recorded {suffix} task {task_id}."


def require_transcript_surface(task_id: str, record: dict[str, object]) -> None:
    """Refuse an engine that cannot serve history, so it never passes as an empty success."""
    if not session_history_wiring.transcript_supported(str(record["engine"])):
        raise unreachable(
            "the transcript cannot be read",
            why=f"engine {record['engine']} has no transcript surface here",
            next_step=f"dev-org session --task {task_id}",
        )


def _unproven(error: CliError) -> str:
    """Why the caller's identity was refused, short enough for one line (CLI-R14).

    The ``error:`` line already says the read is refused, so the trailing
    "denied by default" is dropped to leave room for the refused role.
    """
    return (error.why or error.message).removesuffix("; denied by default")


def require_task_scope(args: argparse.Namespace, task_id: str, record: dict[str, object]) -> None:
    """Refuse a caller who is not verified, or whose project is not the task's own.

    Each refusal names the access level that stopped it, the role that was
    refused, and a role that may read the session (CLI-R8). Every role may read
    inside its own project, so ``observer``, the least of them, is enough there.
    """
    what = f"the transcript of {task_id}"
    try:
        scope = steer._session_caller_scope(args)
    except CliError as error:
        raise read_refused(
            what,
            level="identity",
            reason=f"role {args.role or 'operator'} refused, {_unproven(error)}",
            allow="on the hub, run it as role operator with a proven --actor",
        ) from error
    if not steer._in_task_scope(scope, record):
        raise read_refused(
            what,
            level="project scope",
            reason=f"role {scope.role} in {scope.project_id} does not cover this task",
            allow="use role observer or operator, with the task's own --org and --project",
        )


def print_transcript(session_id: str) -> None:
    """Print the session's transcript, line by line.

    The store path comes from the engine surface (ADR-DEV-015), never from
    this command hardcoding the engine's storage location.
    """
    store = session_history_wiring.opencode_session_store()
    history = session_history_wiring.SessionHistory(store=store)
    for line in history.render(session_id):
        result(line)
