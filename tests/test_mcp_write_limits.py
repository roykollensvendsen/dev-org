"""Agents change things over MCP only where the owner allowed it (issue #781).

Each changing command has one MCP tool, off until the owner switches it on for
an agent and a project. A call outside the agent's project is refused, and an
owner-only call is refused and waits among what needs the owner, naming the
agent that asked (P15, ADR-DEV-030).
"""

from __future__ import annotations

from dev_org import cli
from dev_org.entries.api.mcp import acts
from dev_org.entries.api.mcp.service import McpService
from dev_org.foundation.policy import OWNER_ONLY_COMMANDS
from dev_org.foundation.policy.engine import PolicyEngine
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support.identity import verify_identity

AGENT = {
    "actor_id": "agent-7",
    "actor_type": "human",
    "verified": True,
    "organization_id": "o-1",
    "project_id": "p-1",
    "role": "worker",
}


class FakeCli:
    """Records every command line a changing tool runs."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> str:
        self.calls.append(argv)
        return "done\n"


def _service() -> tuple[McpService, FakeCli]:
    fake = FakeCli()
    service = McpService(store=InMemoryStore(), policy=PolicyEngine(version="test", rules=[]), run_act=fake)
    return service, fake


def test_every_changing_command_has_a_tool_that_starts_switched_off() -> None:
    service, fake = _service()
    principal = verify_identity(AGENT)
    names = {tool.name for tool in service.tools_visible_to(principal)}
    for command in acts.CHANGING_COMMANDS:
        assert command in cli.COMMANDS
        assert acts.tool_name(command) in {t.name for t in acts.acts_group().tools}
        assert acts.tool_name(command) not in names
    result = service.act(principal=principal, tool="act.restart", project="p-1", args=("781",))
    assert result["status"] == "refused"
    assert fake.calls == []


def test_an_allowed_call_runs_its_command_with_yes() -> None:
    service, fake = _service()
    principal = verify_identity(AGENT)
    service.allow_tool(agent="agent-7", project="p-1", tool="act.restart")
    names = {tool.name for tool in service.tools_visible_to(principal)}
    assert "act.restart" in names
    assert "act.stop" not in names
    result = service.act(principal=principal, tool="act.restart", project="p-1", args=("781",))
    assert result["status"] == "done"
    assert fake.calls == [["restart", "781", "--yes"]]


def test_a_call_outside_the_agents_project_is_refused() -> None:
    service, fake = _service()
    principal = verify_identity(AGENT)
    service.allow_tool(agent="agent-7", project="p-1", tool="act.restart")
    service.allow_tool(agent="agent-7", project="p-2", tool="act.restart")
    result = service.act(principal=principal, tool="act.restart", project="p-2", args=("9",))
    assert result["status"] == "refused"
    assert result["reason"] == "outside the agent's project"
    assert fake.calls == []


def test_an_owner_only_call_is_refused_and_waits_for_the_owner() -> None:
    service, fake = _service()
    principal = verify_identity(AGENT)
    assert "merge" in OWNER_ONLY_COMMANDS
    service.allow_tool(agent="agent-7", project="p-1", tool="act.merge")
    result = service.act(principal=principal, tool="act.merge", project="p-1", args=("449",))
    assert result["status"] == "waits-for-owner"
    assert fake.calls == []
    assert service.needs_owner() == [
        {
            "kind": "owner-only",
            "command": "merge",
            "args": ["449"],
            "project": "p-1",
            "asked_by": "agent-7",
            "reason": "only the owner may merge",
        }
    ]
