"""The use cases the REST and MCP entries share (A77), apart from the loop.

:class:`EntryService` explains a queue delay and evaluates a write action
against the policy, the same way for every entry. It lived in
:mod:`dev_org.service`, which also wires the loop, the deliveries and the
database, so an entry that imported it reached nearly all of dev-org (issue
#4487). Here it reaches only the records it reads, the policy it is handed,
and the one clock the board wiring builds (GEN-R44, issue #3920).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from dev_org import board_wiring as _board_wiring
from dev_org.core.message_channel import MessageEvents
from dev_org.core.queue_insight import DelayRecords, QueueInsight
from dev_org.state.models import Event

if TYPE_CHECKING:
    from dev_org.identity import PrincipalContext
    from dev_org.policy.engine import PolicyEngine


class EntryRecords(DelayRecords, MessageEvents, Protocol):
    """The records every entry uses: what explains a queue delay, and the event log refusals go to."""


class EntryService:
    """The use cases a REST or MCP client can drive, evaluated once here.

    ``queue_delay`` is read-only. ``perform_action`` evaluates the concrete
    action with the caller's verified role against the same ``PolicyEngine``
    the gateway and API use; every call is re-evaluated against current
    policy, and a refusal is logged as an audit event tied to the caller.
    ``source`` labels the entry that drove the call (``"mcp"`` or ``"rest"``)
    so the append-only log records which boundary performed it.
    """

    def __init__(self, *, store: EntryRecords, policy: PolicyEngine, source: str) -> None:
        """Bind the service to the store, the policy, its entry, and the program's one clock (GEN-R44)."""
        self.store = store
        self.policy = policy
        self.source = source
        self._insight = QueueInsight(store=store, clock=_board_wiring.entry_clock())

    def queue_delay(self, *, principal: PrincipalContext, task_id: str) -> dict[str, Any]:
        """The reason for a queue delay, within the client's project scope.

        The insight use case reads the task from the store. A task outside the
        client's project scope is treated as unknown rather than revealed.
        """
        task = self.store.get_task(task_id)
        if task is None or not principal.in_scope(
            organization_id=task.organization_id, project_id=task.project_id
        ):
            return {"task_id": task_id, "found": False, "reason": "task is not known in scope"}
        return self._insight.delay_reason(task_id)

    def perform_action(
        self, *, principal: PrincipalContext, action: str, resource: str, task_id: str | None = None
    ) -> dict[str, Any]:
        """Evaluate one write action and refuse it when the client lacks mandate.

        ``task_id`` is optional project scoping the resource; when given and
        the task is known, the call is also checked against the task's project.
        A denied action returns an ``allow=False`` result whose reason and
        policy version come straight from the same ``PolicyEngine`` the API
        client uses, and the refusal is appended to the audit log.
        """
        if task_id is not None:
            task = self.store.get_task(task_id)
            if task is not None and not principal.in_scope(
                organization_id=task.organization_id, project_id=task.project_id
            ):
                return self._refuse(principal, task_id, "action is outside the client's project scope")

        decision = self.policy.evaluate(
            actor=principal.actor_id, role=principal.role, action=action, resource=resource
        )
        if decision.decision != "allow":
            refusal = self._refuse(
                principal,
                task_id,
                decision.rationale,
                policy_version=decision.policy_version,
                requires_approval=decision.decision == "requires approval",
            )
            self._audit(
                principal,
                {
                    "event_type": "access.refused",
                    "action": action,
                    "resource": resource,
                    "task_id": task_id,
                    "decision": decision.decision,
                    "policy_version": decision.policy_version,
                },
            )
            return refusal

        return {
            "allow": True,
            "action": action,
            "resource": resource,
            "rationale": decision.rationale,
            "policy_version": decision.policy_version,
        }

    def _refuse(
        self,
        principal: PrincipalContext,
        task_id: str | None,
        reason: str,
        *,
        policy_version: str | None = None,
        requires_approval: bool = False,
    ) -> dict[str, Any]:
        """A structured refusal with a reason tied to the active policy version."""
        return {
            "allow": False,
            "requires_approval": requires_approval,
            "reason": reason,
            "policy_version": policy_version or self.policy.version,
            "actor": principal.actor_id,
            "task_id": task_id,
        }

    def _audit(
        self,
        principal: PrincipalContext,
        record: dict[str, Any],
    ) -> None:
        """Append one identity-scoped action record to the append-only log.

        ``record`` carries the event type and any event payload; the actor,
        organization, and project always come from the verified context so a
        record cannot misattribute itself, and the source is the entry that
        drove the call.
        """
        event_type = str(record.pop("event_type"))
        self.store.append_event(
            Event(
                id=f"ev-{uuid.uuid4().hex[:12]}",
                event_type=event_type,
                organization_id=principal.organization_id,
                project_id=principal.project_id,
                task_id=record.get("task_id"),
                source=self.source,
                occurred_at=datetime.now(UTC),
                recorded_at=datetime.now(UTC),
                payload={"actor": principal.actor_id, **record},
            )
        )


__all__ = ["EntryRecords", "EntryService"]
