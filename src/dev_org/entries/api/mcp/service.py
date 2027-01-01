"""MCP server: insight and write-mandate refusal for a human-identified client.

Part of epic's MCP work, acceptance tests A74/A77. The MCP server is a
top-level composition root (ADR-DEV-013), the same position the CLI and the
REST entry occupy: it wires the durable store, the queue-delay insight use
case, the ``PolicyEngine``, and shared identity verification together and
exposes them as MCP tools. The use cases themselves live once in the shared
``EntryService`` (A77), so a write action refused over MCP carries the same
decision and policy version as one refused over REST, from identical use-case
code and a shared verified identity.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.entries.api.mcp import acts, views
from dev_org.entries.api.mcp.registry import Tool, ToolGroup, ToolRegistry, role_access_level
from dev_org.service.loop.entry_service import EntryService

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.foundation.policy.engine import PolicyEngine
    from dev_org.foundation.support.identity import PrincipalContext
    from dev_org.service.loop.entry_service import EntryRecords


class McpService:
    """The MCP-facing use cases: insight, action, and the tool registry.

    ``insight`` is read-only. ``perform_action`` delegates to the shared
    ``EntryService``, which evaluates the concrete action with the caller's
    verified role against the same ``PolicyEngine`` the API and gateway use;
    every call is re-evaluated against current policy, and a refusal is logged
    as an audit event tied to the caller and sourced ``"mcp"``. The tool
    registry (A75) decides which tool groups a client is shown: only enabled,
    qualified groups whose required access the client's level reaches.
    """

    def __init__(
        self,
        *,
        store: EntryRecords,
        policy: PolicyEngine,
        registry: ToolRegistry | None = None,
        run_view: Callable[[list[str]], str] | None = None,
        run_act: Callable[[list[str]], str] | None = None,
    ) -> None:
        """Bind the service to the store, the policy engine, and the tool registry.

        The read views' group (issue #779) is offered at read level unless the
        registry already holds a group of that id. ``run_view`` runs a view's
        command and returns what it prints; it defaults to dev-org's own CLI.
        The changing tools' group (issue #781) is offered at work level, but
        each tool stays off until the owner allows it; ``run_act`` runs them.
        """
        self.store = store
        self.policy = policy
        self.registry = registry or ToolRegistry()
        if all(group.id != "views" for group in self.registry.groups):
            self.registry.register(views.views_group())
        if all(group.id != "acts" for group in self.registry.groups):
            self.registry.register(acts.acts_group())
        self._run_view = run_view
        self.acts = acts.Acts(run=run_act or acts.run_cli)
        self._entries = EntryService(store=store, policy=policy, source="mcp")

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
        offered = self.registry.tools_for(role_access_level(principal.role))
        allowed = set(self.acts.grants.tools_for(agent=principal.actor_id, project=principal.project_id))
        return tuple(
            tool for tool in offered if not tool.name.startswith(acts.TOOL_PREFIX) or tool.name in allowed
        )

    def allow_tool(self, *, agent: str, project: str, tool: str) -> None:
        """The owner switches one changing tool on for one agent and project."""
        self.acts.grants.allow(agent=agent, project=project, tool=tool)

    def act(
        self, *, principal: PrincipalContext, tool: str, project: str, args: tuple[str, ...] = ()
    ) -> dict[str, object]:
        """Run one changing tool for a verified agent, within what the owner allowed.

        An owner-only command is refused and waits among what needs the owner,
        naming the agent; a call outside the agent's project, or one the owner
        has not switched on, is refused and runs nothing.
        """
        return self.acts.call(
            agent=principal.actor_id,
            agent_project=principal.project_id,
            project=project,
            tool=tool,
            args=args,
        )

    def needs_owner(self) -> list[dict[str, object]]:
        """The owner-only calls agents asked for, each with the agent that asked."""
        return self.acts.owner_requests.as_needs()

    def read_view(
        self, *, principal: PrincipalContext, view: str, issue: int | None = None
    ) -> dict[str, object]:
        """One read view's document, exactly as its command's ``--json`` prints it.

        Every verified client reaches read level, so the principal is only
        proof that identity was checked; reading changes nothing.
        """
        del principal
        if self._run_view is None:
            return views.read_view(view, issue)
        return views.read_view(view, issue, run=self._run_view)

    def read_resource(self, uri: str) -> dict[str, object]:
        """The document behind one view resource address, for reads and watches."""
        name, issue = views.view_of_uri(uri)
        if self._run_view is None:
            return views.read_view(name, issue)
        return views.read_view(name, issue, run=self._run_view)

    def queue_delay(self, *, principal: PrincipalContext, task_id: str) -> dict[str, Any]:
        """The reason for a queue delay, within the client's project scope."""
        return self._entries.queue_delay(principal=principal, task_id=task_id)

    def perform_action(
        self, *, principal: PrincipalContext, action: str, resource: str, task_id: str | None = None
    ) -> dict[str, Any]:
        """Evaluate one write action and refuse it when the client lacks mandate."""
        return self._entries.perform_action(
            principal=principal, action=action, resource=resource, task_id=task_id
        )


__all__ = ["McpService"]
