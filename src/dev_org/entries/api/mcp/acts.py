"""Changing tools over MCP, each off until the owner allows it (issue #781).

Every dev-org command that changes something has one MCP tool, ``act.<command>``,
which runs the command with ``--yes`` (P15). A tool does nothing for an agent
until the owner switches it on for that agent and one project
(:class:`WriteGrants`). A command only the owner may carry out is never run:
the call is refused and kept in :class:`OwnerRequests`, with the agent that
asked, among what needs the owner. Moving has its own slices and is not here.
"""

from __future__ import annotations

import contextlib
import importlib
import io
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.entries.api.mcp.registry import AccessLevel, Tool, ToolGroup
from dev_org.foundation.policy.owner_only import is_owner_only

if TYPE_CHECKING:
    from collections.abc import Callable

#: The commands that change something, each offered as one ``act.`` tool.
CHANGING_COMMANDS: tuple[str, ...] = (
    "answer",
    "approve",
    "interrupt",
    "merge",
    "message",
    "restart",
    "send",
    "start",
    "steer",
    "stop",
)

TOOL_PREFIX = "act."


def tool_name(command: str) -> str:
    """The MCP tool that runs one changing command."""
    return f"{TOOL_PREFIX}{command}"


def command_of(tool: str) -> str:
    """The changing command an ``act.`` tool runs, or a ``KeyError``."""
    command = tool.removeprefix(TOOL_PREFIX)
    if not tool.startswith(TOOL_PREFIX) or command not in CHANGING_COMMANDS:
        msg = f"no changing tool named {tool!r}"
        raise KeyError(msg)
    return command


def acts_group() -> ToolGroup:
    """The work-level group with one tool per changing command."""
    tools = tuple(
        Tool(tool_name(command), f"Run `dev-org {command} --yes`; off until the owner allows it.")
        for command in CHANGING_COMMANDS
    )
    return ToolGroup(
        id="acts",
        description="Change things as the commands do, where the owner allowed it.",
        required_access=AccessLevel.WORK,
        tools=tools,
    )


@dataclass
class WriteGrants:
    """Which changing tools the owner switched on, per agent and project."""

    _on: set[tuple[str, str, str]] = field(default_factory=set)

    def allow(self, *, agent: str, project: str, tool: str) -> None:
        """Switch one tool on for one agent in one project."""
        command_of(tool)
        self._on.add((agent, project, tool))

    def revoke(self, *, agent: str, project: str, tool: str) -> None:
        """Switch one tool off again for that agent and project."""
        self._on.discard((agent, project, tool))

    def allows(self, *, agent: str, project: str, tool: str) -> bool:
        """Whether the owner switched this tool on for this agent and project."""
        return (agent, project, tool) in self._on

    def tools_for(self, *, agent: str, project: str) -> tuple[str, ...]:
        """The tools switched on for this agent in this project, in command order."""
        return tuple(tool_name(c) for c in CHANGING_COMMANDS if (agent, project, tool_name(c)) in self._on)


@dataclass(frozen=True)
class OwnerRequest:
    """One owner-only action an agent asked for, waiting for the owner."""

    agent: str
    project: str
    command: str
    args: tuple[str, ...]


@dataclass
class OwnerRequests:
    """The owner-only actions agents asked for, in the order they asked."""

    _items: list[OwnerRequest] = field(default_factory=list)

    def add(self, request: OwnerRequest) -> None:
        """Keep one request among what needs the owner."""
        self._items.append(request)

    @property
    def items(self) -> tuple[OwnerRequest, ...]:
        """Every waiting request, oldest first."""
        return tuple(self._items)

    def as_needs(self) -> list[dict[str, object]]:
        """The requests as entries of what needs the owner, naming who asked."""
        return [
            {
                "kind": "owner-only",
                "command": r.command,
                "args": list(r.args),
                "project": r.project,
                "asked_by": r.agent,
                "reason": f"only the owner may {r.command}",
            }
            for r in self._items
        ]


def run_cli(argv: list[str]) -> str:
    """Run one dev-org command in this process and return what it prints."""
    # The CLI is the composition edge: it is loaded only when a tool acts.
    cli = importlib.import_module("dev_org.cli")
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        cli.main(argv)
    return out.getvalue()


@dataclass
class Acts:
    """Decides and runs one changing call: allowed, refused, or for the owner."""

    grants: WriteGrants = field(default_factory=WriteGrants)
    owner_requests: OwnerRequests = field(default_factory=OwnerRequests)
    run: Callable[[list[str]], str] = run_cli

    def call(
        self, *, agent: str, agent_project: str, project: str, tool: str, args: tuple[str, ...]
    ) -> dict[str, object]:
        """Carry out one changing call, or say why it was not carried out."""
        command = command_of(tool)
        base: dict[str, object] = {"tool": tool, "project": project, "agent": agent}
        if is_owner_only(command):
            self.owner_requests.add(OwnerRequest(agent, project, command, args))
            return {**base, "status": "waits-for-owner", "reason": f"only the owner may {command}"}
        if project != agent_project:
            return {**base, "status": "refused", "reason": "outside the agent's project"}
        if not self.grants.allows(agent=agent, project=project, tool=tool):
            return {**base, "status": "refused", "reason": "the owner has not switched it on"}
        output = self.run([command, *args, "--yes"])
        return {**base, "status": "done", "output": output}


__all__ = [
    "CHANGING_COMMANDS",
    "Acts",
    "OwnerRequest",
    "OwnerRequests",
    "WriteGrants",
    "acts_group",
    "command_of",
    "run_cli",
    "tool_name",
]
