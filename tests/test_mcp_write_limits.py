"""Changing tools over MCP act only where the owner allowed it (issue #781).

Every changing command has a tool that starts off; the owner switches it on
per agent and per project. A call outside the agent's project is refused, and
an owner-only call is refused and waits among what needs the owner, with the
agent that asked (P15, ADR-DEV-030).
"""

from __future__ import annotations

import pytest

from dev_org import cli
from dev_org.identity import PrincipalContext
from dev_org.mcp.actions import CHANGING_COMMANDS, ActionCall, tool_name
from dev_org.mcp.service import McpService
from dev_org.policy import is_owner_only
from dev_org.policy.engine import PolicyEngine
from dev_org.state.store import InMemoryStore


class FakeCli:
    """Records the command lines a changing tool runs."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> str:
        self.calls.append(argv)
        return "done\n"


def _principal(actor: str, role: str = "worker", project: str = "dev-org") -> PrincipalContext:
    return PrincipalContext(
        actor_id=actor,
        actor_type="agent" if role != "owner" else "human",
        organization_id="org",
        project_id=project,
        role=role,
    )


def _service() -> tuple[McpService, FakeCli]:
    fake = FakeCli()
    service = McpService(
        store=InMemoryStore(), policy=PolicyEngine(version="test", rules=[]), run_action=fake
    )
    return service, fake


OWNER = _principal("roy", role="owner")
AGENT = _principal("agent-1")


def test_every_changing_command_has_a_tool_that_starts_off() -> None:
    service, fake = _service()
    for command in CHANGING_COMMANDS:
        assert command in cli.COMMANDS
    registered = {t.name for group in service.registry.groups for t in group.tools}
    assert {tool_name(c) for c in CHANGING_COMMANDS} <= registered
    for who in (OWNER, AGENT):
        assert not any(t.name.startswith("act.") for t in service.tools_visible_to(who))
    result = service.call_action(principal=AGENT, call=ActionCall("restart"))
    assert result["allow"] is False
    assert "not switched this tool on" in result["reason"]
    assert fake.calls == []


def test_an_allowed_call_runs_its_command() -> None:
    service, fake = _service()
    service.grants.switch_on(by_role="owner", agent="agent-1", project="dev-org", tool="act.restart")
    assert tool_name("restart") in {t.name for t in service.tools_visible_to(AGENT)}
    result = service.call_action(principal=AGENT, call=ActionCall("restart", ("--update",)))
    assert result == {"allow": True, "tool": "act.restart", "output": "done\n"}
    assert fake.calls == [["restart", "--update"]]
    other = _principal("agent-2")
    assert service.call_action(principal=other, call=ActionCall("restart"))["allow"] is False


def test_only_the_owner_switches_a_tool_on() -> None:
    service, _ = _service()
    with pytest.raises(PermissionError):
        service.grants.switch_on(by_role="worker", agent="agent-1", project="dev-org", tool="act.stop")


def test_a_call_outside_the_agents_project_is_refused() -> None:
    service, fake = _service()
    service.grants.switch_on(by_role="owner", agent="agent-1", project="dev-org", tool="act.stop")
    result = service.call_action(principal=AGENT, call=ActionCall("stop", project="other"))
    assert result["allow"] is False
    assert "outside the agent's project" in result["reason"]
    elsewhere = _principal("agent-1", project="other")
    assert service.call_action(principal=elsewhere, call=ActionCall("stop"))["allow"] is False
    assert fake.calls == []


def test_an_owner_only_call_is_refused_and_waits_on_the_owner() -> None:
    service, fake = _service()
    for command in ("approve", "merge"):
        service.grants.switch_on(by_role="owner", agent="agent-1", project="dev-org", tool=tool_name(command))
    result = service.call_action(principal=AGENT, call=ActionCall("approve", ("781",)))
    assert result["allow"] is False
    assert result["needs_owner"] is True
    protected = ActionCall("merge", ("--pr", "900"), protected=True)
    assert service.call_action(principal=AGENT, call=protected)["needs_owner"] is True
    assert fake.calls == []
    waiting = service.needs_owner(principal=OWNER)
    assert [(w["agent"], w["command"], w["args"]) for w in waiting] == [
        ("agent-1", "approve", ["781"]),
        ("agent-1", "merge", ["--pr", "900"]),
    ]
    assert service.call_action(principal=AGENT, call=ActionCall("merge", ("--pr", "901")))["allow"]


def test_the_owner_only_rule_lives_in_policy() -> None:
    assert is_owner_only("approve")
    assert is_owner_only("merge", protected=True)
    assert not is_owner_only("merge")
    assert not is_owner_only("stop", protected=True)
