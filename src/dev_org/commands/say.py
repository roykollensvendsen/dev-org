"""The ``say`` command: send the operator's words into a running delivery.

DEL-R44 names this command: words sent with ``dev-org say <issue> "<words>"``
reach the running session through the engine's own way to steer a session at
work — opencode's synthetic-input channel, the same in-band delivery the
engine itself uses — and never as a second prompt, which the engine refuses
while one prompt is active. The engine's session id comes from the durable
log's ``session.started`` event, which the delivery records with ``started``.

Once the engine has taken the words in — the server admitted the message —
dev-org writes ``said``: an ``operator.said`` record carrying the text and
the session, alongside the steer admission and consumption evidence. That
proves receipt, not that the engine acted on them; the view says only what
was observed. An engine session never says: the attempt mark (DEL-R23) is
refused with exit code 4 before any session write, so the engine's words
never count as the operator's.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import service
from dev_org.cli_shell import Exit, not_allowed, result, unreachable, usage
from dev_org.state.models import Event

if TYPE_CHECKING:
    import argparse

    from dev_org.identity import PrincipalContext


def say(args: argparse.Namespace) -> int:
    """Send the operator's words into a running delivery session (DEL-R44).

    ``dev-org say 13 "keep the currency symbol in front"`` delivers the text
    into the engine session recorded for issue 13 through the engine's own
    steering channel. The words are admitted by the engine's server, and the
    ``said`` record (``operator.said``) plus the steer admission and
    consumption evidence are appended to the durable log, attributed to the
    operator, the session and the task. A refusal is "not allowed" (exit 4),
    an unreachable engine is exit 3, and a task with no recorded session says
    so honestly on stdout with exit 0 (CLI-R8). ``--dry-run`` names what
    would be said and sends nothing.
    """
    issue = str(args.issue or "").strip()
    text = str(args.words or "").strip()
    attempt_id = args.attempt_id or ""
    # DEL-R23: an engine session never says. The attempt mark in this
    # process's environment is refused with exit code 4 before any session
    # write, so the engine's words never count as the operator's.
    attempt_refusal = service._gate_attempt_mark("say")
    if attempt_refusal:
        return attempt_refusal
    if not issue:
        raise usage("say needs an issue", next_step='dev-org say 13 "your words"')
    task_id = _task_id_for(issue)
    if not task_id:
        raise usage(
            f"the issue {issue!r} is not an issue number",
            why="say takes an issue number, GH-<n>, or t-GH-<n>",
            next_step='dev-org say 13 "your words"',
        )
    if not text:
        raise usage("say needs words to send", next_step=f'dev-org say {issue} "your words"')
    # Saying is the operator's hub mandate (issue #211): refused outside the
    # hub before any session write, with the mandate reason.
    service._gate_privileged("say")
    record = service._session_record_for_task(task_id, attempt_id or None)
    if not record or not record.get("session_id"):
        result(f"no engine session recorded for task {task_id}.")
        return Exit.OK
    session_id = str(record["session_id"])
    # 1. verified identity and project scope, before any engine session write.
    scope = service._operator_scope(args, verb="say")
    if not service._in_task_scope(scope, record):
        raise not_allowed(
            f"you may not say to {task_id}",
            why=f"caller {scope.actor_id} is outside the project scope of the task",
            next_step="on the hub, run this as the operator",
        )
    # 2. a read-only operator cannot say: the role must be able to write.
    if not service._can_steer(scope.role):
        raise not_allowed(
            f"you may not say to {task_id}",
            why=f"role {scope.role} is read-only",
            next_step="ask an operator or worker role to say",
        )
    if args.dry_run:
        # The dry run names the target and the words, and sends nothing: the
        # operator sees exactly what `say` would deliver before it delivers.
        result(f"would say to #{_number_of(task_id)} (session {session_id}): {text!r}")
        return Exit.OK
    # 3. deliver through the engine's own steering channel — never a second
    #    prompt — and let the server's admission prove the engine took the
    #    words in.
    try:
        message_id = service.SessionSteer().steer(session_id=session_id, text=text)
    except service.SteerError as error:
        raise unreachable(
            "the engine could not be reached",
            why=str(error),
            next_step="dev-org session --task " + task_id,
        ) from error
    # 4. the evidence: admission and consumption (the steer receipt), then
    #    `said` — the operator.said record with the text and the session,
    #    which proves receipt, not action.
    service._record_steer_evidence(
        record,
        scope=scope,
        message_id=message_id,
        task_id=task_id,
        attempt_id=attempt_id,
    )
    _record_said(
        record, scope=scope, task_id=task_id, attempt_id=attempt_id, session_id=session_id, text=text
    )
    result(f"said to #{_number_of(task_id)} (message {message_id}).")
    return Exit.OK


def _task_id_for(issue: str) -> str | None:
    """The task id one issue names, or None when the words are not an issue.

    ``say`` takes the issue the way the operator reads it: a bare number
    (``13``), a GitHub id (``GH-13``), or the task id itself (``t-GH-13``).
    """
    raw = issue.strip()
    if raw.startswith("t-GH-"):
        return raw if raw[5:].isdigit() else None
    number = raw.removeprefix("GH-").removeprefix("#")
    if not number.isdigit():
        return None
    return f"t-GH-{number}"


def _number_of(task_id: str) -> str:
    """The issue number a task id names, for the operator-facing line."""
    return task_id.removeprefix("t-GH-")


def _record_said(  # noqa: PLR0913 - the event carries the record's own fields
    record: dict[str, object],
    *,
    scope: PrincipalContext,
    task_id: str,
    attempt_id: str,
    session_id: str,
    text: str,
) -> None:
    """Append the ``said`` record once the engine has taken the words in.

    DEL-R44: ``operator.said`` carries the text and the session it reached.
    It proves receipt — the engine's server admitted the message — and says
    nothing about whether the engine acted on them. Best-effort like every
    durable append from a command: an unreachable log never fails the words
    already delivered.
    """
    now = datetime.now(UTC)
    event = Event(
        id=f"ev-{uuid.uuid4().hex[:12]}",
        event_type="operator.said",
        organization_id=str(record.get("organization_id") or scope.organization_id),
        project_id=str(record.get("project_id") or scope.organization_id),
        task_id=task_id,
        attempt_id=attempt_id or None,
        source="say",
        occurred_at=now,
        recorded_at=now,
        payload={
            "text": text,
            "session": session_id,
            "actor_id": scope.actor_id,
            "role": scope.role,
        },
    )
    service._append_steer_event(event)


__all__ = ["say"]
