"""The dev-org MCP server: expose insight and action tools to MCP clients.

Builds an ``MCPServer`` (the official MCP Python SDK) over ``McpService``.
Each tool takes the client's verified identity claims and runs identity
verification before doing anything; a client that cannot be verified (a bare
model/subscription account, or missing identity) is denied by default with a
reason. Read scoping and policy enforcement live in ``McpService``, so the
server object here is a thin adapter that owns no domain logic (ADR-DEV-013).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver import MCPServer

from dev_org.mcp.identity import IdentityDeniedError, PrincipalContext, verify_identity

if TYPE_CHECKING:
    from dev_org.mcp.service import McpService


class McpServer:
    """An MCP server exposing insight and action tools over the same service.

    The tools are registered on an ``MCPServer`` from the MCP Python SDK. The
    identity claims are the per-call credentials: each tool verifies them
    first and refuses a client that grants nothing.
    """

    def __init__(self, *, service: McpService) -> None:
        """Bind the server to the service that owns insight and policy."""
        self.service = service
        self.server = MCPServer(name="dev-org", version="0.1.0")
        self.server.tool(
            name="insight.queue_delay",
            description="Explain why a task has not advanced, from the durable store.",
        )(self.queue_delay)
        self.server.tool(
            name="access.perform_action",
            description="Evaluate one write action and perform it only when the client has mandate.",
        )(self.perform_action)

    def _principal(self, claims: dict[str, Any] | None) -> PrincipalContext:
        """Verify the presented identity claims or deny understandably."""
        try:
            return verify_identity(claims)
        except IdentityDeniedError as error:
            msg = f"identity denied: {error}"
            raise PermissionError(msg) from None

    def list_tools_for(self, claims: dict[str, Any]) -> list[dict[str, str]]:
        """The tools offered to one client, filtered by its access level (A75).

        Only enabled and qualified tool groups whose required access the
        caller's verified role reaches are advertised, so a read client sees
        only read-level tools and a work or administrator client sees its own
        level too. The list is a profile the client may use; the
        ``PolicyEngine`` still decides every actual action.
        """
        principal = self._principal(claims)
        return [
            {"name": tool.name, "description": tool.description}
            for tool in self.service.tools_visible_to(principal)
        ]

    def queue_delay(self, claims: dict[str, Any], task_id: str) -> dict[str, Any]:
        """Insight tool: the reason for a queue delay, within project scope."""
        principal = self._principal(claims)
        return self.service.queue_delay(principal=principal, task_id=task_id)

    def perform_action(
        self, claims: dict[str, Any], action: str, resource: str, task_id: str | None = None
    ) -> dict[str, Any]:
        """Action tool: evaluate one write action against current policy."""
        principal = self._principal(claims)
        return self.service.perform_action(
            principal=principal,
            action=action,
            resource=resource,
            task_id=task_id,
        )


__all__ = ["McpServer"]
