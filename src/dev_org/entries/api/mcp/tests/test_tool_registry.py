"""The tool registry and access gating, checked against acceptance test A75.

Issue #94 (epic #84)'s criteria, mapped one test each:

1. register a qualified tool group and deactivate another (A75);
2. connect MCP clients with read, work, and administrator access; each sees
   only its level (A75);
3. only enabled and qualified tools are offered to a client (A75).

The registry only filters what a client is shown; the ``PolicyEngine`` still
decides every actual action, and deactivating one group does not disturb the
others (A75).
"""

from __future__ import annotations

from dev_org.entries.api.mcp import McpServer, McpService, Tool, ToolGroup, ToolRegistry
from dev_org.entries.api.mcp.identity import verify_identity
from dev_org.entries.api.mcp.registry import AccessLevel, role_access_level
from dev_org.entries.api.mcp.views import VIEWS
from dev_org.foundation.policy import PolicyEngine
from dev_org.foundation.state.store import InMemoryStore

#: A read-level client: the observer lane (a human analysis conversation).
READ = {
    "actor_id": "reader-1",
    "actor_type": "human",
    "verified": True,
    "organization_id": "o-1",
    "project_id": "p-1",
    "role": "observer",
}

#: A work-level client: the operator role that executes assigned work.
WORK = dict(READ, actor_id="worker-1", role="operator")

#: An administrator: the owner role.
ADMIN = dict(READ, actor_id="owner-1", role="owner")

#: The read views every verified client reads (issue #779), offered at read level.
VIEW_TOOLS = {view.tool for view in VIEWS.values()}


def standard_groups() -> tuple[ToolGroup, ...]:
    """The tool groups offered across the access levels, per specification 4.0."""
    return (
        ToolGroup(
            id="insight",
            description="Status, timelines, and measurements.",
            required_access=AccessLevel.READ,
            tools=(Tool("insight.queue_delay", "Explain why a task has not advanced."),),
        ),
        ToolGroup(
            id="access",
            description="One own effective rights and advance action assessment.",
            required_access=AccessLevel.READ,
            tools=(Tool("access.perform_action", "Evaluate one write action against policy."),),
        ),
        ToolGroup(
            id="work",
            description="Assigned issues and checkpoints.",
            required_access=AccessLevel.WORK,
            tools=(Tool("work.assignments", "The issues assigned to this client."),),
        ),
        ToolGroup(
            id="administration",
            description="Optional administration of the organization.",
            required_access=AccessLevel.ADMIN,
            tools=(Tool("administration.inspect_others", "Inspect another identity's effective access."),),
        ),
    )


def make_service(*groups: ToolGroup) -> McpService:
    """A service whose registry starts populated with the given groups."""
    registry = ToolRegistry(groups or standard_groups())
    return McpService(store=InMemoryStore(), policy=PolicyEngine(version="3.0", rules=[]), registry=registry)


def principal(claims: dict[str, object]) -> object:
    """The verified PrincipalContext for a set of claims."""
    return verify_identity(claims)


# 1. Register a qualified group and deactivate another -----------------------


def test_register_a_qualified_tool_group_and_deactivate_another():
    registry = ToolRegistry()
    registry.register(
        ToolGroup(
            id="work",
            description="Assigned issues and checkpoints.",
            required_access=AccessLevel.WORK,
            tools=(Tool("work.assignments", "The issues assigned to this client."),),
        )
    )
    registry.register(
        ToolGroup(
            id="administration",
            description="Optional administration.",
            required_access=AccessLevel.ADMIN,
            tools=(Tool("administration.inspect_others", "Inspect another identity's access."),),
        )
    )
    registry.deactivate("administration")

    by_id = {group.id: group for group in registry.groups}
    work = by_id["work"]
    administration = by_id["administration"]
    # Registering made the group qualified and enabled.
    assert work.qualified is True
    assert work.enabled is True
    # Deactivating disabled exactly that group and left the other untouched.
    assert administration.enabled is False
    assert work.enabled is True


def test_deactivating_one_group_does_not_reach_the_others_or_api_clients():
    service = make_service()
    service.deactivate_group("administration")
    # The administrator still sees the work and read groups; only the
    # deactivated administration group is gone.
    names = {t.name for t in service.tools_visible_to(principal(ADMIN))}
    assert "administration.inspect_others" not in names
    assert "work.assignments" in names
    assert "insight.queue_delay" in names
    # The action lane still goes through the shared policy untouched by the
    # registry: a write call is evaluated, never short-circuited.
    result = service.perform_action(
        principal=principal(WORK), action="publish_branch", resource="branch/x", task_id=None
    )
    assert result["allow"] is False
    assert result["policy_version"] == "3.0"


# 2. Read, work, and administrator clients each see only their level ---------


def test_read_work_and_admin_clients_each_see_only_their_level():
    service = make_service()

    read_names = {t.name for t in service.tools_visible_to(principal(READ))}
    work_names = {t.name for t in service.tools_visible_to(principal(WORK))}
    admin_names = {t.name for t in service.tools_visible_to(principal(ADMIN))}

    # Read: only the read-level groups, the read views among them.
    assert read_names == {"insight.queue_delay", "access.perform_action"} | VIEW_TOOLS
    # Work: read plus the work-level group, never the administrator group.
    assert work_names == read_names | {"work.assignments"}
    assert "administration.inspect_others" not in work_names
    # Administrator: read, work, and the administrator group together.
    assert admin_names == read_names | {"work.assignments", "administration.inspect_others"}


def test_the_access_level_derives_from_the_verified_role():
    assert role_access_level("owner") is AccessLevel.ADMIN
    for role in ("operator", "approver", "worker"):
        assert role_access_level(role) is AccessLevel.WORK
    assert role_access_level("observer") is AccessLevel.READ
    # An unknown role falls back to the least privilege, never wider.
    assert role_access_level("someone-else") is AccessLevel.READ


def test_a_client_connected_through_the_mcp_server_sees_only_its_level():
    server = McpServer(service=make_service())
    read = {tool["name"] for tool in server.list_tools_for(READ)}
    work = {tool["name"] for tool in server.list_tools_for(WORK)}
    admin = {tool["name"] for tool in server.list_tools_for(ADMIN)}
    assert read == {"insight.queue_delay", "access.perform_action"} | VIEW_TOOLS
    assert work == read | {"work.assignments"}
    assert admin == read | {"work.assignments", "administration.inspect_others"}


# 3. Only enabled and qualified tools are offered ----------------------------


def test_only_enabled_and_qualified_groups_are_offered():
    registry = ToolRegistry()
    registry.register(
        ToolGroup(
            id="read-gate",
            description="A read group that is later deactivated.",
            required_access=AccessLevel.READ,
            tools=(Tool("read-gate.one", "A read-gated tool."),),
        )
    )
    registry.register(
        ToolGroup(
            id="work-gate",
            description="A work group that is later unqualified.",
            required_access=AccessLevel.WORK,
            tools=(Tool("work-gate.two", "A work-gated tool."),),
        )
    )
    registry.register(
        ToolGroup(
            id="live-gate",
            description="A qualified, enabled work group.",
            required_access=AccessLevel.WORK,
            tools=(Tool("live-gate.three", "A tool every work client sees."),),
        )
    )
    registry.deactivate("read-gate")
    registry.mark_qualified("work-gate", qualified=False)

    names = {tool.name for tool in registry.tools_for(AccessLevel.ADMIN)}
    # The deactivated and the unqualified group are absent; the enabled,
    # qualified group is present for an administrator.
    assert names == {"live-gate.three"}


def test_registering_replaces_and_re_enabling_restores_a_group():
    registry = ToolRegistry()
    registry.register(
        ToolGroup(
            id="work",
            description="Assigned issues and checkpoints.",
            required_access=AccessLevel.WORK,
            tools=(Tool("work.assignments", "The issues assigned to this client."),),
        )
    )
    registry.deactivate("work")
    assert {t.name for t in registry.tools_for(AccessLevel.WORK)} == set()
    registry.enable("work")
    assert {t.name for t in registry.tools_for(AccessLevel.WORK)} == {"work.assignments"}
