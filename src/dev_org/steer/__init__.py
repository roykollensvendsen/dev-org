"""Who may steer a live session, and what a caller's task scope covers.

The steer checks moved here from :mod:`dev_org.service` (issue #1586, slice
S5 of the module map). The service imports them and keeps no copy. The
durable log and the role's access level are reached through :func:`wire`, so
this module never imports the service or the MCP server, which import the
service back.
"""

from __future__ import annotations

import contextlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import cli_shell, issued_tokens
from dev_org.identity import IdentityDeniedError, PrincipalContext, verify_identity
from dev_org.state.models import Event

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from dev_org.state.store import Store

__all__ = [
    "append_steer_event",
    "can_steer",
    "in_task_scope",
    "operator_scope",
    "record_steer_evidence",
    "session_caller_scope",
    "session_id_for_attempt",
    "session_record_for_task",
    "steer_event",
    "wire",
]


def _no_store() -> Store | None:
    return None


def _no_events() -> list[Event] | None:
    return []


def _read_only(_role: str) -> bool:
    return False


@dataclass
class _Wiring:
    """The service's own readers this module calls, set once by :func:`wire`."""

    durable_store: Callable[[], Store | None] = _no_store
    durable_events: Callable[[], list[Event] | None] = _no_events
    may_work: Callable[[str], bool] = _read_only


_wiring = _Wiring()


def wire(
    *,
    durable_store: Callable[[], Store | None],
    durable_events: Callable[[], list[Event] | None],
    may_work: Callable[[str], bool],
) -> None:
    """Connect the durable log and the role check the service owns.

    Until the service wires them, no store is reachable, no event is read,
    and every role is read-only, so an unwired call never grants a steer.
    """
    _wiring.durable_store = durable_store
    _wiring.durable_events = durable_events
    _wiring.may_work = may_work


def can_steer(role: str) -> bool:
    """Whether a verified role may send operator input into a live session.

    Steering is a write to a running session (section 8.9, A83): reads are
    never write authority. Only a role whose access level reaches work (an
    operator, approver, or worker) may steer; a role with only read access
    (an observer, or an unknown role) is refused before any engine write.
    """
    return _wiring.may_work(role)


def record_steer_evidence(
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
        append_steer_event(
            steer_event(
                event_type=event_type,
                target=target,
                scope=scope,
                message_id=message_id,
                now=now,
            )
        )


def steer_event(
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


def append_steer_event(event: Event) -> None:
    """Best-effort durable append of one steer-evidence event.

    A failure to reach the durable log never fails the steer; the event is
    dropped silently like the delivery sink's other best-effort writes, so
    the CLI keeps working offline.
    """
    store = _wiring.durable_store()
    if store is None:
        return
    # A durable-log write never fails the CLI, whatever the store raises.
    with contextlib.suppress(Exception):
        store.append_event(event)


def session_id_for_attempt(events: list[Event], task_id: str, attempt_id: str | None = None) -> str | None:
    """The engine session id of the newest matching ``session.started`` event.

    A pure scan over events so the attempt-selection rule is unit-testable
    (issue #193). Without ``attempt_id`` the newest session for the task wins;
    with it, events not tagged with that run identity are skipped, so a prior
    attempt's own session can be selected even after a later one exists.
    """
    for event in reversed(events):
        if event.event_type != "session.started" or event.task_id != task_id:
            continue
        if attempt_id and event.attempt_id != attempt_id:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        session_id = payload.get("engine_session_id")
        if isinstance(session_id, str) and session_id:
            return session_id
    return None


def session_record_for_task(task_id: str, attempt_id: str | None = None) -> dict[str, object] | None:
    """The session id, engine, and scope recorded for a task (durable log).

    The newest ``session.started`` event for the task is the authoritative
    task -> session mapping: it carries the engine's session id, the engine
    that ran the delivery (the event's ``source``), and the task's own
    organization and project scope. None when the durable log is unreachable
    or the task has no recorded session, so the caller reports that honestly.
    When ``attempt_id`` is given, only that run identity's events are
    considered, so a prior attempt's own session and scope can be selected
    (issue #193), the same rule ``session_id_for_attempt`` applies.
    """
    events = _wiring.durable_events()
    if not events:
        return None
    for event in reversed(events):
        if event.event_type != "session.started" or event.task_id != task_id:
            continue
        if attempt_id and event.attempt_id != attempt_id:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        session_id = payload.get("engine_session_id")
        if not (isinstance(session_id, str) and session_id):
            continue
        return {
            "session_id": session_id,
            "engine": event.source or "acp",
            "organization_id": event.organization_id,
            "project_id": event.project_id,
        }
    return None


def operator_scope(args: argparse.Namespace, *, verb: str) -> PrincipalContext:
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
        raise cli_shell.not_allowed(
            message,
            why=str(error),
            next_step="on the hub, run this as the operator",
        ) from error


def session_caller_scope(args: argparse.Namespace) -> PrincipalContext:
    """Verify the session ---actor/---project identity and project scope."""
    return operator_scope(args, verb="session")


def in_task_scope(scope: PrincipalContext, record: dict[str, object]) -> bool:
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
