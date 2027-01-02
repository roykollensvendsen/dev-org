"""Who may steer a running session, and the evidence a steer leaves (issue #1652).

Moved out of ``dev_org.service.loop.service`` unchanged (slice S5 of the module map): the
role check, the task -> session lookup on the durable log, the operator's
verified scope, and the admission and consumption events a steer records.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from dev_org.adapters.agents.session_steer import SessionSteer, SteerError
from dev_org.foundation.state.models import Event
from dev_org.foundation.support import issued_tokens
from dev_org.foundation.support.access_levels import AccessLevel, role_access_level
from dev_org.foundation.support.identity import IdentityDeniedError, PrincipalContext, verify_identity
from dev_org.service.hosts.hub_store import open_hub_store
from dev_org.service.journal.follow.watch import durable_events, durable_task_events
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

__all__ = [
    "SessionSteer",
    "SteerError",
    "_append_steer_event",
    "_can_steer",
    "_in_task_scope",
    "_operator_scope",
    "_record_steer_evidence",
    "_session_caller_scope",
    "_session_id_for_attempt",
    "_session_record_for_task",
    "_steer_event",
    "durable_events",
    "durable_task_events",
    "take_words",
]


def _can_steer(role: str) -> bool:
    """Whether a verified role may send operator input into a live session.

    Steering is a write to a running session (section 8.9, A83): reads are
    never write authority. Only a role whose access level reaches work (an
    operator, approver, or worker) may steer; a role with only read access
    (an observer, or an unknown role) is refused before any engine write.
    """
    return role_access_level(role) in (AccessLevel.WORK, AccessLevel.ADMIN)


def take_words(session_id: str, text: str, *, record: Callable[[str], None]) -> str:
    """Send words through the engine's steering channel; record them only once it took them (DEL-R44).

    The words go in as a steer into the running session, never as a new
    prompt or session. ``record`` gets the message id the engine answered
    with, and runs only after that answer: a refusal or a silent engine
    raises ``SteerError`` and nothing is recorded.
    """
    message_id = SessionSteer().steer(session_id=session_id, text=text)
    record(message_id)
    return message_id


def _record_steer_evidence(
    record: dict[str, object],
    *,
    scope: PrincipalContext,
    message_id: str,
    task_id: str,
    attempt_id: str,
) -> None:
    """Append admission and consumption evidence for one steer to the durable log.

    Admission evidence is the server's receipt (``message_id``); consumption
    evidence is a distinct ``steer.consumed`` event on the same timeline
    (section 8.9: a receipt proves admission, a distinct event proves
    consumption). Both are attributed to the operator (actor id + role), the
    session, and the task, and are best-effort: an unreachable durable log
    never fails the already-performed steer, but the receipt it reflects was
    still the engine's own admission.
    """
    now = datetime.now(UTC)
    target: dict[str, object] = {
        "organization_id": str(record.get("organization_id") or scope.organization_id),
        "project_id": str(record.get("project_id") or scope.project_id),
        "task_id": task_id,
        "attempt_id": attempt_id,
        "session_id": str(record.get("session_id") or ""),
    }
    for event_type in ("steer.admitted", "steer.consumed"):
        _append_steer_event(
            _steer_event(
                event_type=event_type,
                target=target,
                scope=scope,
                message_id=message_id,
                now=now,
            )
        )


def _steer_event(
    *,
    event_type: str,
    target: dict[str, object],
    scope: PrincipalContext,
    message_id: str,
    now: datetime,
) -> Event:
    """One durable steer-evidence event, attributed to operator and session."""
    return Event(
        id=f"ev-{uuid.uuid4().hex[:12]}",
        event_type=event_type,
        organization_id=str(target["organization_id"]),
        project_id=str(target["project_id"]),
        task_id=str(target["task_id"]),
        attempt_id=str(target["attempt_id"]) or None,
        source="steer",
        occurred_at=now,
        recorded_at=now,
        payload={
            "actor_id": scope.actor_id,
            "role": scope.role,
            "session_id": str(target["session_id"]),
            "message_id": message_id,
        },
    )


class SteerEvents(Protocol):
    """The one write steering needs: adding to the event log."""

    def append_event(self, event: Event) -> None:
        """Append an event to the append-only log."""
        ...


def _evidence_store() -> SteerEvents | None:
    """The durable log, for adding events only; None when it is unreachable.

    The concrete store is built here and handed on as the narrow contract
    (issue #3072), so recording a steer reaches no other kind of record.
    Direct durable-store reach is hub-only (issue #211): without believable
    hub credentials no connection is opened at all.
    """
    return open_hub_store()


def _append_steer_event(event: Event) -> None:
    """Best-effort durable append of one steer-evidence event.

    A failure to reach the durable log never fails the steer; the event is
    dropped silently like the delivery sink's other best-effort writes, so
    the CLI keeps working offline.
    """
    store = _evidence_store()
    if store is None:
        return
    try:
        store.append_event(event)
    except Exception:  # noqa: BLE001 - a durable-log write never fails the CLI
        return


def _session_id_for_attempt(events: list[Event], task_id: str, attempt_id: str | None = None) -> str | None:
    """The engine session id of the newest matching ``session.started`` event.

    A pure scan over events so the attempt-selection rule is unit-testable
    (issue #193). Without ``attempt_id`` the newest session for the task wins;
    with it, events not tagged with that run identity are skipped, so a prior
    attempt's own session can be selected even after a later one exists.
    """
    found = _newest_session(events, task_id, attempt_id)
    return found[1] if found else None


def _newest_session(events: list[Event], task_id: str, attempt_id: str | None) -> tuple[Event, str] | None:
    """The newest matching ``session.started`` event that names an engine session, with that id."""
    for event in reversed(events):
        if event.event_type != "session.started" or event.task_id != task_id:
            continue
        if attempt_id and event.attempt_id != attempt_id:
            continue
        session_id = _engine_session_id(event)
        if session_id:
            return event, session_id
    return None


def _engine_session_id(event: Event) -> str | None:
    """The engine session id the event carries; None when it is missing, empty, or not text."""
    payload = event.payload if isinstance(event.payload, dict) else {}
    session_id = payload.get("engine_session_id")
    return session_id if isinstance(session_id, str) and session_id else None


def _session_record_for_task(task_id: str, attempt_id: str | None = None) -> dict[str, object] | None:
    """The session id, engine, and scope recorded for a task (durable log).

    The newest ``session.started`` event for the task is the authoritative
    task -> session mapping: it carries the engine's session id, the engine
    that ran the delivery (the event's ``source``), and the task's own
    organization and project scope. None when the task has no recorded
    session; a durable log that cannot be read raises the shared "log cannot
    be read" error (exit 3), so it never passes for "nothing recorded"
    (CLI-R8, issue #5498). When ``attempt_id`` is given, only that run
    identity's events are considered, so a prior attempt's own session and
    scope can be selected (issue #193), the same rule
    ``_session_id_for_attempt`` applies.
    """
    events = durable_task_events(task_id)
    if events is None:
        raise cli_errors.log_unreadable()
    found = _newest_session(events, task_id, attempt_id)
    if found is None:
        return None
    event, session_id = found
    return {
        "session_id": session_id,
        "engine": event.source or "acp",
        "organization_id": event.organization_id,
        "project_id": event.project_id,
    }


def _operator_scope(args: argparse.Namespace, *, verb: str) -> PrincipalContext:
    """Verify the ---actor/---project identity and project scope for a command.

    The operator surfaces (transcript read, steering) require a caller whose
    typed ---actor is proven by an issued token (CLI-R3, issue #271) and a
    project scope. A typed flag alone is refused as "not allowed" (exit 4).
    ``verb`` names the commanding surface in the refusal.
    """
    claims: dict[str, object] = {
        "actor_id": args.actor_id or "",
        "organization_id": args.organization_id or "",
        "project_id": args.project_id or "",
        "role": args.role or "operator",
        "actor_type": "human",
        "verified": issued_tokens.proves_actor(args.actor_id),
    }
    try:
        return verify_identity(claims)
    except IdentityDeniedError as error:
        message = f"you may not use {verb} here"
        raise cli_errors.not_allowed(
            message,
            why=str(error),
            next_step="on the hub, run this as the operator",
        ) from error


def _session_caller_scope(args: argparse.Namespace) -> PrincipalContext:
    """Verify the session ---actor/---project identity and project scope."""
    return _operator_scope(args, verb="session")


def _in_task_scope(scope: PrincipalContext, record: dict[str, object]) -> bool:
    """Whether a verified caller may read this task's transcript.

    The caller's project scope must cover the task's own recorded scope; a
    caller outside it is denied. When the task's scope was not recorded, an
    empty comparison refuses every caller, so an unscoped read is never
    granted by guessing.
    """
    return scope.in_scope(
        organization_id=str(record.get("organization_id") or ""),
        project_id=str(record.get("project_id") or ""),
    )
