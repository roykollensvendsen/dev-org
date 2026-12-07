"""The ``steer`` command: send a prompt into a running delivery session."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service
from dev_org.cli_shell import Exit, not_allowed, resolve_task, resolve_text, result, unreachable, usage

if TYPE_CHECKING:
    import argparse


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
    unreachable engine is exit 3, and a task with no session is "there is
    nothing" on stdout with exit 0 (CLI-R8).
    """
    task_id = resolve_task(
        getattr(args, "issue_positional", None), getattr(args, "task_id", ""), command="steer"
    )
    text = resolve_text(
        getattr(args, "text_words", None), getattr(args, "text", None), command="steer", noun="words"
    )
    attempt_id = getattr(args, "attempt_id", "") or ""
    if not task_id:
        raise usage("steer needs a task", next_step="dev-org steer --help")
    # Steering is the operator's hub mandate (issue #211): a node can steer a
    # delivery it runs, but a session never can — refused with the mandate reason
    # before any session write.
    service._gate_privileged("steer")
    if service._durable_events() is None:
        # The log itself could not be read: "could not be read" (exit 3),
        # never the "there is nothing" below (CLI-R8).
        raise service._log_unreadable()
    record = service._session_record_for_task(task_id, attempt_id or None)
    if not record or not record.get("session_id"):
        del args
        suffix = f" attempt {attempt_id} for" if attempt_id else "for"
        result(f"no engine session recorded {suffix} task {task_id}.")
        return Exit.OK
    # 1. verified identity and project scope, before any engine session write.
    scope = service._operator_scope(args, verb="steer")
    if not service._in_task_scope(scope, record):
        raise not_allowed(
            f"you may not steer {task_id}",
            why=f"caller {scope.actor_id} is outside the project scope of the task",
            next_step="on the hub, run this as the operator",
        )
    # 2. a read-only operator cannot steer: the role must be able to write.
    if not service._can_steer(scope.role):
        raise not_allowed(
            f"you may not steer {task_id}",
            why=f"role {scope.role} is read-only",
            next_step="ask an operator or worker role to steer",
        )
    session_id = str(record["session_id"])
    try:
        message_id = service.SessionSteer().steer(session_id=session_id, text=text)
    except service.SteerError as error:
        raise unreachable(
            "the engine could not be reached",
            why=str(error),
            next_step="dev-org session --task " + task_id,
        ) from error
    # 3. admission (the server receipt) and consumption evidence, attributed
    #    to the operator and the session, appended to the durable log.
    service._record_steer_evidence(
        record,
        scope=scope,
        message_id=message_id,
        task_id=task_id,
        attempt_id=attempt_id,
    )
    result(f"delivered to {session_id} (message {message_id}).")
    return Exit.OK
