"""The ``steer`` command: send a prompt into a running delivery session."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.cli import privilege
from dev_org.entries.cli.cli_shell import CliError, Exit, not_allowed, result, unreachable, usage, wrong_state
from dev_org.service.delivery import steer as _steer

if TYPE_CHECKING:
    import argparse

    from dev_org.foundation.support.identity import PrincipalContext


def _permitted_scope(args: argparse.Namespace, record: dict[str, object], task_id: str) -> PrincipalContext:
    """The caller's verified scope, once it covers the task and may write; raise when refused.

    The order is part of the answer: identity first, then the project scope,
    then the role, so a caller outside the project learns nothing about roles.
    """
    scope = _steer._operator_scope(args, verb="steer")
    if not _steer._in_task_scope(scope, record):
        raise not_allowed(
            f"you may not steer {task_id}",
            why=f"caller {scope.actor_id} is outside the project scope of the task",
            next_step="on the hub, run this as the operator",
        )
    if not _steer._can_steer(scope.role):
        raise not_allowed(
            f"you may not steer {task_id}",
            why=f"role {scope.role} is read-only",
            next_step="ask an operator or worker role to steer",
        )
    return scope


def _send(session_id: str, text: str, task_id: str) -> str:
    """Send the text to the engine session and return its receipt; raise when it is unreachable."""
    try:
        return _steer.SessionSteer().steer(session_id=session_id, text=text)
    except _steer.SteerError as error:
        raise unreachable(
            "the engine could not be reached",
            why=str(error),
            next_step="dev-org session --task " + task_id,
        ) from error


def no_session(task_id: str, attempt_id: str) -> CliError:
    """The refusal for a task, or one named attempt, with no recorded engine session (CLI-R28, exit 1)."""
    what = f"attempt {attempt_id} of task {task_id}" if attempt_id else f"task {task_id}"
    return wrong_state(
        f"no engine session is recorded for {what}",
        why="no delivery of it has started an engine session, so nothing was sent",
        next_step="dev-org status",
    )


def steer(args: argparse.Namespace) -> int:
    """Send a prompt into a running delivery session to debug and steer (#156).

    Delivers the operator's text to the engine session for a task through
    opencode's own HTTP synthetic-input API (delivery ``steer``) — the same
    in-band channel the engine itself uses — so the running session receives
    it without a second ACP connection (which opencode refuses while a
    prompt is active). The session id comes from the durable log's
    ``session.started`` event; the message is reported by its admitted id,
    or the concrete failure is named. Nothing here touches the engine's ACP
    stdio.

    Steering is gated (t-GH-194): the caller must present a verified
    identity whose project scope covers the task, and must hold a role that
    can write to a live session. A read-only operator (a role with only read
    access, such as an observer, or any client without the required scope) is
    refused before any engine write. Each authorized steer leaves admission
    and consumption evidence in the durable log, attributed to the operator,
    the session, and the task. A refusal is "not allowed" (exit 4), an
    unreachable engine or durable log is exit 3 with nothing sent, and a
    task with no session is refused with exit 1 and a ``next:`` line, so a
    script never takes undelivered words for delivered ones (CLI-R28).
    """
    task_id = args.task_id or ""
    text = args.text or ""
    attempt_id = args.attempt_id or ""
    if not task_id:
        raise usage("steer needs a task", next_step="dev-org steer --help")
    # Steering is the operator's hub mandate (issue #211): a node can steer a
    # delivery it runs, but a session never can — refused with the mandate reason
    # before any session write.
    privilege.gate_privileged("steer")
    # The lookup raises "the log cannot be read" (exit 3) for an unreadable
    # store, so an empty answer below always comes from a log that was read.
    record = _steer._session_record_for_task(task_id, attempt_id or None)
    if not record or not record.get("session_id"):
        raise no_session(task_id, attempt_id)
    # 1. every check of the caller, before any engine session write.
    scope = _permitted_scope(args, record, task_id)
    # 2. the engine session write itself.
    session_id = str(record["session_id"])
    message_id = _send(session_id, text, task_id)
    # 3. admission (the server receipt) and consumption evidence, attributed
    #    to the operator and the session, appended to the durable log.
    _steer._record_steer_evidence(
        record,
        scope=scope,
        message_id=message_id,
        task_id=task_id,
        attempt_id=attempt_id,
    )
    result(f"delivered to {session_id} (message {message_id}).")
    return Exit.OK
