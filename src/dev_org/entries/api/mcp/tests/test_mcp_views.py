"""Agents read every view through MCP as the same JSON (issue #779).

Each read view of ``dev-org.view.v1`` has one read-only MCP tool that returns
exactly what its command prints with ``--json``, and one resource an agent can
subscribe to and be told about when it changes.
"""

from __future__ import annotations

import asyncio
import json
import pathlib
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.api.mcp import views
from dev_org.entries.api.mcp.registry import AccessLevel
from dev_org.entries.api.mcp.server import McpServer
from dev_org.entries.api.mcp.service import McpService
from dev_org.entries.cli import completion
from dev_org.foundation.policy.engine import PolicyEngine
from dev_org.foundation.state.store import InMemoryStore
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    import pytest

SCHEMA_PATH = pathlib.Path(cli.__file__).parent / "schemas" / "dev-org.view.v1.json"
CLAIMS = {
    "actor_id": "human-1",
    "actor_type": "human",
    "verified": True,
    "organization_id": "o-1",
    "project_id": "p-1",
    "role": "observer",
}


class FakeCli:
    """Stands in for the dev-org CLI: prints a document per command line."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.printed: list[str] = []
        self.state = "idle"

    def __call__(self, argv: list[str]) -> str:
        self.calls.append(argv)
        view = "issue" if argv[0] == "show" else argv[0]
        printed = json.dumps(
            {"format": "dev-org.view.v1", "view": view, "read_at": str(len(self.calls)), "s": self.state}
        )
        self.printed.append(printed)
        return printed


def _server(tmp_path: pathlib.Path, fake: FakeCli) -> McpServer:
    del tmp_path
    store = InMemoryStore()
    service = McpService(store=store, policy=PolicyEngine(version="test", rules=[]), run_view=fake)
    return McpServer(service=service)


def test_every_view_of_the_schema_has_a_read_tool_and_resource() -> None:
    """A view the schema names without a tool fails here."""
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    named = set(schema["properties"]["view"]["enum"])
    assert set(views.VIEWS) == named
    group = views.views_group()
    assert group.required_access is AccessLevel.READ
    assert {tool.name for tool in group.tools} == {f"view.{name}" for name in named}


def _view_commands() -> set[str]:
    """Every command whose ``--json`` prints a ``dev-org.view.v1`` document.

    The command line's own option help names the format, so a new view
    command is found here without anyone listing it. ``show`` keeps its
    ``dev-org.issue.v1`` help (BOARD-R41) yet prints the issue view too.
    """
    named = {
        command
        for command, options in completion.COMMAND_OPTIONS.items()
        for option in options
        if "--json" in option.flags and "dev-org.view.v1" in option.help
    }
    return named | {"show"}


def test_a_view_command_without_a_tool_fails() -> None:
    """Each command that prints a read view has a read-only MCP tool for it."""
    commands = _view_commands()
    assert commands >= {"status", "needs", "places", "diagnose"}
    offered = {view.command: view.tool for view in views.VIEWS.values()}
    tools = {tool.name for tool in views.views_group().tools}
    missing = sorted(command for command in commands if offered.get(command) not in tools)
    assert missing == [], f"view commands without an MCP tool: {missing}"


def test_the_tool_returns_exactly_the_command_json(tmp_path: pathlib.Path) -> None:
    """Each tool runs its view's command with ``--json`` and returns that document unchanged."""
    fake = FakeCli()
    server = _server(tmp_path, fake)
    for name, view in views.VIEWS.items():
        issue = 7 if view.takes_issue else None
        document = server.read_view(CLAIMS, name, issue)
        assert fake.calls[-1] == view.argv(issue)
        assert fake.calls[-1][-1] == "--json"
        assert document == json.loads(fake.printed[-1])
    assert ["show", "7", "--json"] in fake.calls
    tools = {tool["name"] for tool in server.list_tools_for(CLAIMS)}
    assert {view.tool for view in views.VIEWS.values()} <= tools


def test_the_real_command_and_the_tool_print_one_document(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without a stand-in, the tool returns what ``dev-org places --json`` prints."""
    # The command and the tool read the same stand-in board, never the live
    # GitHub (issue #4809).
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda *_a, **_k: [])
    cli.main(["places", "--json"])
    printed = json.loads(capsys.readouterr().out)
    service = McpService(store=InMemoryStore(), policy=PolicyEngine(version="test", rules=[]))
    document = McpServer(service=service).read_view(CLAIMS, "places")
    assert printed["view"] == "places"
    assert {k: v for k, v in document.items() if k != "read_at"} == {
        k: v for k, v in printed.items() if k != "read_at"
    }


def test_a_subscribed_view_is_announced_when_it_changes(tmp_path: pathlib.Path) -> None:
    """A subscriber is told of a change; a new read time alone is no change."""
    fake = FakeCli()
    server = _server(tmp_path, fake)
    server.subscribe("devorg://view/status")
    server.subscribe("devorg://view/issue/7")
    sent: list[str] = []

    async def notify(uri: str) -> None:
        sent.append(uri)

    assert asyncio.run(server.notify_changes(notify)) == []
    assert asyncio.run(server.notify_changes(notify)) == []
    fake.state = "running"
    assert asyncio.run(server.notify_changes(notify)) == ["devorg://view/status", "devorg://view/issue/7"]
    assert sent == ["devorg://view/status", "devorg://view/issue/7"]
    server.unsubscribe("devorg://view/issue/7")
    fake.state = "done"
    assert asyncio.run(server.notify_changes(notify)) == ["devorg://view/status"]


def test_a_changed_view_reaches_the_sdk_subscription_stream(tmp_path: pathlib.Path) -> None:
    """A change is published on the bus the SDK's ``subscriptions/listen`` streams read."""
    fake = FakeCli()
    server = _server(tmp_path, fake)
    events: list[object] = []
    server.bus.subscribe(events.append)
    server.subscribe("devorg://view/needs")
    assert asyncio.run(server.notify_changes()) == []
    fake.state = "waiting"
    assert asyncio.run(server.notify_changes()) == ["devorg://view/needs"]
    assert [getattr(event, "uri", None) for event in events] == ["devorg://view/needs"]
