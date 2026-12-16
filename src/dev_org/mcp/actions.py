"""Changing tools over MCP: off until the owner switches them on (issue #781).

Every dev-org command that changes something has one MCP tool here, named
``act.<command>``. The tool runs the command itself, the way the read views
do, so the two never drift apart (ADR-DEV-030). A tool is off for every agent
until the owner switches it on for that agent in one project. A call only the
owner may make is never carried out: it is refused and recorded among what
needs the owner, with the agent that asked (P15).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org.mcp.registry import AccessLevel, Tool, ToolGroup
from dev_org.policy import is_owner_only
from dev_org.state.models import Event

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.identity import PrincipalContext
    from dev_org.mcp.registry import ToolGrants
    from dev_org.state.store import Store

#: The event a refused owner-only call leaves, read back by ``owner_requests``.
OWNER_NEEDED = "owner.needed"

#: Every command that changes something, with what its tool does.
CHANGING_COMMANDS: dict[str, str] = {
    "answer": "Answer a question that waits on the owner.",
    "approve": "Carry out an issue's newest split proposal.",
    "interrupt": "Ask a running work loop to stop at a boundary.",
    "merge": "Arm gated auto-merge for one pull request.",
    "message": "Send a question, answer or handover through the worker channel.",
    "restart": "Stop, then start the loop again.",
    "send": "Send a low-level message to a session or role.",
    "steer": "Send a prompt into a running delivery session.",
    "stop": "Stop the loop, or one running attempt.",
}


def tool_name(command: str) -> str:
    """The MCP tool that runs one changing command."""
    return f"act.{command}"


def actions_group() -> ToolGroup:
    """The work-level group holding one tool per changing command."""
    tools = tuple(
        Tool(tool_name(command), f"{text} Runs `dev-org {command}`.")
        for command, text in CHANGING_COMMANDS.items()
    )
    return ToolGroup(
        id="actions",
        description="Change things through dev-org's own commands, where the owner allowed it.",
        required_access=AccessLevel.WORK,
        tools=tools,
    )


@dataclass(frozen=True)
class ActionCall:
    """One call of a changing tool: the command, its arguments and its target."""

    command: str
    args: Sequence[str] = ()
    project: str | None = None
    protected: bool = False


@dataclass
class ActionGate:
    """Decides and carries out changing calls for verified agents."""

    store: Store
    grants: ToolGrants
    run: Callable[[list[str]], str]

    def call(self, principal: PrincipalContext, call: ActionCall) -> dict[str, Any]:
        """Run one changing command, or refuse it with the reason why."""
        if call.command not in CHANGING_COMMANDS:
            msg = f"no changing tool for command {call.command!r}"
            raise KeyError(msg)
        tool = tool_name(call.command)
        project = call.project or principal.project_id
        if project != principal.project_id:
            return _refused(tool, "the target is outside the agent's project")
        if principal.role != "owner" and is_owner_only(call.command, protected=call.protected):
            self._record_owner_request(principal, call)
            refusal = _refused(tool, "only the owner may do this; it waits among what needs the owner")
            return {**refusal, "needs_owner": True}
        if principal.role != "owner" and not self.grants.allows(
            agent=principal.actor_id, project=project, tool=tool
        ):
            return _refused(tool, "the owner has not switched this tool on for this agent and project")
        output = self.run([call.command, *call.args])
        return {"allow": True, "tool": tool, "output": output}

    def _record_owner_request(self, principal: PrincipalContext, call: ActionCall) -> None:
        now = datetime.now(UTC)
        self.store.append_event(
            Event(
                id=f"ev-{uuid.uuid4().hex[:12]}",
                event_type=OWNER_NEEDED,
                organization_id=principal.organization_id,
                project_id=principal.project_id,
                source="mcp",
                occurred_at=now,
                recorded_at=now,
                payload={
                    "actor": principal.actor_id,
                    "command": call.command,
                    "args": list(call.args),
                    "protected": call.protected,
                },
            )
        )


def _refused(tool: str, reason: str) -> dict[str, Any]:
    return {"allow": False, "tool": tool, "reason": reason, "needs_owner": False}


def owner_requests(store: Store, *, project: str) -> list[dict[str, Any]]:
    """What agents asked of the owner in one project, oldest first, each with its agent."""
    return [
        {
            "agent": e.payload.get("actor"),
            "command": e.payload.get("command"),
            "args": e.payload.get("args", []),
            "at": e.occurred_at.isoformat(),
        }
        for e in store.all_events()
        if e.event_type == OWNER_NEEDED and e.project_id == project
    ]


__all__ = [
    "CHANGING_COMMANDS",
    "OWNER_NEEDED",
    "ActionCall",
    "ActionGate",
    "actions_group",
    "owner_requests",
    "tool_name",
]
