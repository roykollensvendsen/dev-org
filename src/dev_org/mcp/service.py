"""MCP server: insight and write-mandate refusal for a human-identified client.

Part of epic #84, acceptance test A74. The MCP server is a top-level
composition root (ADR-DEV-013), the same position the CLI occupies: it wires
the durable store, the queue-delay insight use case, the ``PolicyEngine``, and
identity verification together and exposes them as MCP tools. It reads the
store through the core insight use case and decides actions with the same
``PolicyEngine`` the gateway/API client uses (A70), so a write action refused
over MCP carries the same decision and policy version elsewhere.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org.core.queue_insight import QueueInsight
from dev_org.mcp.registry import Tool, ToolGroup, ToolRegistry, role_access_level
from dev_org.state.models import Event

if TYPE_CHECKING:
    from dev_org.mcp.identity import PrincipalContext
    from dev_org.policy.engine import PolicyEngine
    from dev_org.state.store import Store


class McpService:
    """The MCP-facing use cases: insight, action, and the tool registry.

    ``insight`` is read-only. ``perform_action`` evaluates the concrete action
    with the caller's verified role against the same ``PolicyEngine`` the API
    and gateway use; every call is re-evaluated against current policy, and a
    refusal is logged as an audit event tied to the caller. The tool registry
    (A75) decides which tool groups a client is shown: only enabled, qualified
    groups whose required access the client's level reaches.
    """

    def __init__(self, *, store: Store, policy: PolicyEngine, registry: ToolRegistry | None = None) -> None:
        """Bind the service to the store, the policy engine, and the tool registry."""
        self.store = store
        self.policy = policy
        self.registry = registry or ToolRegistry()
        self._insight = QueueInsight(store=store)

    def register_group(self, group: ToolGroup) -> None:
        """Register a qualified tool group so it is offered to eligible clients."""
        self.registry.register(group)

    def deactivate_group(self, group_id: str) -> None:
        """Deactivate a tool group so it is offered to no client anymore."""
        self.registry.deactivate(group_id)

    def tools_visible_to(self, principal: PrincipalContext) -> tuple[Tool, ...]:
        """The tools offered to a verified client: only its level, gated.

        The client's access level comes from its verified role, and the
        registry returns only the tools of groups that are enabled, qualified,
        and whose required access the level reaches. This is a profile filter,
        not an authorization: the ``PolicyEngine`` still decides each call.
        """
        return self.registry.tools_for(role_access_level(principal.role))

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
        record cannot misattribute itself.
        """
        event_type = str(record.pop("event_type"))
        self.store.append_event(
            Event(
                id=f"ev-{uuid.uuid4().hex[:12]}",
                event_type=event_type,
                organization_id=principal.organization_id,
                project_id=principal.project_id,
                task_id=record.get("task_id"),
                source="mcp",
                occurred_at=datetime.now(UTC),
                recorded_at=datetime.now(UTC),
                payload={"actor": principal.actor_id, **record},
            )
        )


__all__ = ["McpService"]
