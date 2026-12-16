"""Tool registry: gate MCP tool groups by qualification and client access.

Part of epic #84, acceptance test A75. The registry is the component that
decides which tool groups a client is offered. A group is offered only when
it is both qualified (it clears the bar in specification 3.4) and enabled,
and only to a client whose access level reaches the group's requirement.

Registering a group marks it qualified and enabled; deactivating a group
disables it for every client without disturbing the others, so a failure or
deactivation in one group leaves the rest intact. The extension manifest
(#88) supplies further qualified tool groups later; this registry is the
gate they pass through. The registry only filters what a client is *shown*;
the ``PolicyEngine`` still decides every actual call (specification 3.2: a
tool profile grants no right).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable


class AccessLevel(Enum):
    """The access levels an MCP client can hold (specification 3.2, A75).

    A higher level sees everything a lower level can: read < work <
    administrator.
    """

    READ = "read"
    WORK = "work"
    ADMIN = "administrator"


#: Rank per level, used to compare them (read < work < administrator).
_ACCESS_RANK = {
    AccessLevel.READ: 0,
    AccessLevel.WORK: 1,
    AccessLevel.ADMIN: 2,
}


def _at_least(level: AccessLevel, required: AccessLevel) -> bool:
    """Whether ``level`` reaches ``required`` (levels are ordered)."""
    return _ACCESS_RANK[level] >= _ACCESS_RANK[required]


def role_access_level(role: str) -> AccessLevel:
    """The access a verified role reaches, used to filter the tool profile.

    Administrator access is the ``owner`` role. Work access covers the roles
    that execute or review work: ``operator``, ``approver``, and the worker's
    own role. Read access is the observer lane (a human analysis conversation,
    specification section 4). An unknown role falls back to the least
    privilege so a mis-typed role can never widen the advertised profile; the
    ``PolicyEngine`` still decides every actual call.
    """
    if role == "owner":
        return AccessLevel.ADMIN
    if role in ("operator", "approver", "worker"):
        return AccessLevel.WORK
    return AccessLevel.READ


@dataclass(frozen=True)
class Tool:
    """One tool a group offers, as a name and a description for the client."""

    name: str
    description: str


@dataclass(frozen=True)
class ToolGroup:
    """A qualified, versioned collection of tools behind one use-case gate.

    ``required_access`` is the minimum access level a client must hold to be
    offered the group. ``qualified`` and ``enabled`` together gate whether the
    group is offered at all: qualified means it passes the section-3.4 bar,
    enabled means it has not been deactivated.
    """

    id: str
    description: str
    required_access: AccessLevel
    tools: tuple[Tool, ...]
    qualified: bool = True
    enabled: bool = True


class ToolRegistry:
    """Gates tool groups by qualification and by the client's access level.

    The registry is the single place that decides what a client is offered:
    ``tools_for`` returns only the tools of groups that are enabled, qualified,
    and whose required access the caller's level reaches. Mutations
    (register/deactivate) are isolated to the named group.
    """

    def __init__(self, groups: Iterable[ToolGroup] | None = None) -> None:
        """Start empty or from an existing iterable of groups."""
        self._groups: dict[str, ToolGroup] = {}
        for group in groups or ():
            self.register(group)

    @property
    def groups(self) -> tuple[ToolGroup, ...]:
        """Every registered group, in registration order."""
        return tuple(self._groups.values())

    def register(self, group: ToolGroup) -> None:
        """Register a qualified, enabled group, replacing one with the same id.

        Registering is how the manifest (#88) supplies a qualified tool group
        later: the operation advertises the group from now on.
        """
        self._groups[group.id] = ToolGroup(
            id=group.id,
            description=group.description,
            required_access=group.required_access,
            tools=group.tools,
            qualified=True,
            enabled=True,
        )

    def deactivate(self, group_id: str) -> None:
        """Deactivate a registered group: it is offered to no client onwards.

        Deactivation is isolated to the named group; every other group and
        every API client keeps working unchanged.
        """
        self._set_enabled(group_id, enabled=False)

    def enable(self, group_id: str) -> None:
        """Re-enable a deactivated group so it is offered again."""
        self._set_enabled(group_id, enabled=True)

    def mark_qualified(self, group_id: str, *, qualified: bool) -> None:
        """Set a group's qualification status for absence/presence of evidence."""
        group = self._groups.get(group_id)
        if group is None:
            msg = f"no tool group registered with id {group_id!r}"
            raise KeyError(msg)
        self._groups[group_id] = ToolGroup(
            id=group.id,
            description=group.description,
            required_access=group.required_access,
            tools=group.tools,
            qualified=qualified,
            enabled=group.enabled,
        )

    def _set_enabled(self, group_id: str, *, enabled: bool) -> None:
        group = self._groups.get(group_id)
        if group is None:
            msg = f"no tool group registered with id {group_id!r}"
            raise KeyError(msg)
        self._groups[group_id] = ToolGroup(
            id=group.id,
            description=group.description,
            required_access=group.required_access,
            tools=group.tools,
            qualified=group.qualified,
            enabled=enabled,
        )

    def visible_groups(self, access: AccessLevel) -> tuple[ToolGroup, ...]:
        """The groups offered to a client of the given access level.

        A group is offered when it is enabled and qualified and its required
        access is at or below the caller's level. Deactivating or unqualifying
        one group only removes that group, never its neighbours.
        """
        return tuple(
            group
            for group in self._groups.values()
            if group.enabled and group.qualified and _at_least(access, group.required_access)
        )

    def tools_for(self, access: AccessLevel) -> tuple[Tool, ...]:
        """Every tool a client of the given access level may see, in group order."""
        tools: list[Tool] = []
        for group in self.visible_groups(access):
            tools.extend(group.tools)
        return tuple(tools)


class ToolGrants:
    """Which changing tools the owner switched on, per agent and per project.

    A tool that changes something starts off for every agent (ADR-DEV-030,
    issue #781). Only the owner switches it on, for one agent in one project,
    and can switch it off again.
    """

    def __init__(self) -> None:
        """Start with every changing tool off."""
        self._on: set[tuple[str, str, str]] = set()

    def switch_on(self, *, by_role: str, agent: str, project: str, tool: str) -> None:
        """Switch one tool on for one agent in one project; only the owner may."""
        if by_role != "owner":
            msg = "only the owner switches a changing tool on"
            raise PermissionError(msg)
        self._on.add((agent, project, tool))

    def switch_off(self, *, agent: str, project: str, tool: str) -> None:
        """Switch one tool off again for one agent in one project."""
        self._on.discard((agent, project, tool))

    def allows(self, *, agent: str, project: str, tool: str) -> bool:
        """Whether the owner switched this tool on for this agent and project."""
        return (agent, project, tool) in self._on

    def tools_for(self, *, agent: str, project: str) -> frozenset[str]:
        """The tool names switched on for one agent in one project."""
        return frozenset(t for a, p, t in self._on if a == agent and p == project)


__all__ = [
    "AccessLevel",
    "Tool",
    "ToolGrants",
    "ToolGroup",
    "ToolRegistry",
    "role_access_level",
]
