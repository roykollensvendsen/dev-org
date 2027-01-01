"""The protocol side of an ACP session: the client the engine talks back to.

The engine may call the client for files, terminals, permissions and
elicitations; dev-org answers none of them, so each method is a no-op. Session
updates count retried model calls (t-GH-834). This file knows only the
protocol, never the adapter that drives a delivery (slice A1 of the module
map, issue #1596).
"""

from __future__ import annotations

from typing import Any

from acp.client.connection import Client  # type: ignore[attr-defined]  # SDK does not export it in __all__

from dev_org.adapters.agents.retry_count import RetryCounting


class _Client(RetryCounting, Client):
    """A minimal ACP client: no-ops for the agent-initiated methods.

    Session updates count retried model calls (t-GH-834); the signatures mirror ``acp.interfaces.Client``.
    """

    async def auth_status_update(
        self, state: str, accounts: list[Any] | None = None, **kwargs: Any
    ) -> None: ...
    async def complete_elicitation(self, elicitation_id: str, **kwargs: Any) -> None: ...
    async def create_elicitation(self, message: str, mode: Any, **kwargs: Any) -> Any: ...
    async def create_terminal(
        self,
        session_id: str,
        command: str,
        args: list[str] | None = None,
        env: list[Any] | None = None,
        cwd: str | None = None,
        output_byte_limit: int | None = None,
        **kwargs: Any,
    ) -> Any: ...
    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Handle an extension method call; issue #8 does not use extensions."""
        del method, params
        return {}

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None: ...
    async def kill_terminal(self, session_id: str, terminal_id: str, **kwargs: Any) -> Any: ...
    async def mcp_message(
        self,
        server_id: str,
        request_id: str,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
        tool_call_id: str | None = None,
        **kwargs: Any,
    ) -> Any: ...
    def on_connect(self, conn: Any) -> None: ...
    async def read_text_file(
        self, session_id: str, path: str, line: int | None = None, limit: int | None = None, **kwargs: Any
    ) -> Any: ...
    async def release_terminal(self, session_id: str, terminal_id: str, **kwargs: Any) -> Any: ...
    async def request_permission(
        self, session_id: str, tool_call: Any, options: list[Any], **kwargs: Any
    ) -> Any: ...
    async def terminal_output(self, session_id: str, terminal_id: str, **kwargs: Any) -> Any: ...
    async def wait_for_terminal_exit(self, session_id: str, terminal_id: str, **kwargs: Any) -> Any: ...
    async def write_text_file(self, session_id: str, path: str, content: str, **kwargs: Any) -> Any: ...


__all__ = ["_Client"]
