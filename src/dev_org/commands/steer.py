"""The ``steer`` command: send a prompt into a running delivery session."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service

if TYPE_CHECKING:
    import argparse


def steer(args: argparse.Namespace) -> int:  # noqa: PLR0911 - the mandate gate is a legit refusal branch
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
    the session, and the task.
    """
    task_id = args.task_id or ""
    text = args.text or ""
    attempt_id = args.attempt_id or ""
    # DEL-R23: an engine session never steers. The attempt mark in this
    # process's environment is refused with exit code 4 before any session
    # write, so an engine's command never counts as the operator's.
    attempt_refusal = service._gate_attempt_mark("steer")
    if attempt_refusal:
        return attempt_refusal
    # Steering is the operator's hub mandate (issue #211): a node can steer a
    # delivery it runs, but a session never can — refused with the mandate reason
    # before any session write.
    if service._gate_privileged("steer"):
        return 1
    record = service._session_record_for_task(task_id, attempt_id or None)
    if not record or not record.get("session_id"):
        del args
        suffix = f" attempt {attempt_id} for" if attempt_id else "for"
        print(f"dev-org steer: no engine session recorded {suffix} task {task_id}.")  # noqa: T201
        return 0
    # 1. verified identity and project scope, before any engine session write.
    scope = service._operator_scope(args, verb="steer")
    if scope is None:
        return 1  # the refusal message is already printed
    if not service._in_task_scope(scope, record):
        print(  # noqa: T201
            f"dev-org steer: denied: caller {scope.actor_id} is outside the project scope of task {task_id}."
        )
        return 1
    # 2. a read-only operator cannot steer: the role must be able to write.
    if not service._can_steer(scope.role):
        print(  # noqa: T201
            f"dev-org steer: denied: role {scope.role} is read-only and cannot steer a session."
        )
        return 1
    session_id = str(record["session_id"])
    try:
        message_id = service.SessionSteer().steer(session_id=session_id, text=text)
    except service.SteerError as error:
        print(f"dev-org steer: {error}")  # noqa: T201
        return 1
    # 3. admission (the server receipt) and consumption evidence, attributed
    #    to the operator and the session, appended to the durable log.
    service._record_steer_evidence(
        record,
        scope=scope,
        message_id=message_id,
        task_id=task_id,
        attempt_id=attempt_id,
    )
    print(f"dev-org steer: delivered to {session_id} (message {message_id}).")  # noqa: T201
    return 0
