"""The MCP server, checked against acceptance test A74.

Issue #93 (epic #84)'s criteria, mapped one test each:

1. a human-identified MCP client asks for the reason for a queue delay: the
   insight query goes directly via MCP without dashboard dependence (A74);
2. the same client tries an action without write mandate: it is refused, with
   an understandable reason tied to the policy version (A74);
3. the MCP client's identity is verified; a model/subscription account alone
   grants nothing (section 4).

Plus that the insight reads the durable store, stays within the client's
project scope, and gives time range/source references/missing measurements.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import anyio
import pytest

from dev_org.entries.api.mcp import IdentityDeniedError, McpServer, McpService
from dev_org.entries.api.mcp.identity import verify_identity
from dev_org.foundation.policy import CREATE_PR, PUBLISH_BRANCH, PolicyEngine, Rule
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore

#: A human with read access but no write mandate in the worker profile.
HUMAN = {
    "actor_id": "human-1",
    "actor_type": "human",
    "verified": True,
    "organization_id": "o-1",
    "project_id": "p-1",
    "role": "observer",
}

#: A representative worker profile: branch publishing and PR are allowed for
#: workers; the observer role has no such rule, so every write is denied.
RULES = [
    Rule(
        PUBLISH_BRANCH,
        "allow",
        roles=frozenset({"worker"}),
        reason="branch publishing is within the mandate",
    ),
    Rule(CREATE_PR, "allow", roles=frozenset({"worker"}), reason="opening a PR is within the mandate"),
]


def make_store() -> InMemoryStore:
    store = InMemoryStore()
    store.save_task(
        Task(
            id="t-1",
            organization_id="o-1",
            project_id="p-1",
            external_id="1",
            title="fix the flaky test",
            priority="P1",
        )
    )
    store.save_attempt(
        Attempt(
            id="a-1",
            task_id="t-1",
            status="running",
            started_at=datetime(2026, 11, 27, 9, 0, tzinfo=UTC),
        )
    )
    store.append_event(
        Event(
            id="ev-1",
            event_type="task.progress",
            organization_id="o-1",
            project_id="p-1",
            task_id="t-1",
            attempt_id="a-1",
            source="acp",
            occurred_at=datetime(2026, 11, 27, 9, 0, tzinfo=UTC),
            recorded_at=datetime(2026, 11, 27, 9, 0, tzinfo=UTC),
            payload={"agent_reported": True, "text": "started the branch"},
        )
    )
    return store


def make_service() -> McpService:
    policy = PolicyEngine(version="2.1", rules=RULES)
    return McpService(store=make_store(), policy=policy)


def make_server() -> McpServer:
    return McpServer(service=make_service())


def principal(claims: dict[str, object] | None = None) -> object:
    """The verified PrincipalContext for a set of claims (identity verified)."""
    return verify_identity(claims or HUMAN)


# 1. Insight goes directly via MCP, from the store, without a dashboard -----


def test_a_human_mcp_client_gets_a_queue_delay_reason_directly():
    server = make_server()
    result = server.queue_delay(claims=HUMAN, task_id="t-1")
    assert result["found"] is True
    assert result["task_id"] == "t-1"
    assert "status is running" in result["reason"]
    assert result["sources"]
    assert set(result["time_range"]) == {"covered_from", "updated_at"}
    assert isinstance(result["in_state_seconds"], int)


def test_the_same_insight_via_the_mcp_sdk_call_tool_path():
    """The tool is callable the way an MCP client calls it, not only directly."""
    server = make_server()

    async def run() -> list[object]:
        tools = await server.server.list_tools()
        names = [t.name for t in tools]
        assert "insight.queue_delay" in names
        assert "access.perform_action" in names
        result = await server.server.call_tool("insight.queue_delay", {"claims": HUMAN, "task_id": "t-1"})
        assert result.is_error is False
        return names

    names = anyio.run(run)
    assert [name for name in names if not name.startswith("view.")] == [
        "insight.queue_delay",
        "access.perform_action",
    ]


def test_insight_outside_the_project_scope_is_not_revealed():
    service = make_service()
    other = dict(HUMAN, project_id="p-2")
    result = service.queue_delay(principal=principal(other), task_id="t-1")
    assert result["found"] is False
    assert "not known" in result["reason"]


def test_insight_reports_missing_measurements_when_progress_is_stale():
    store = make_store()
    policy = PolicyEngine(version="2.1", rules=RULES)
    started = datetime.now(UTC) - timedelta(minutes=40)
    store.save_attempt(Attempt(id="a-1", task_id="t-1", status="running", started_at=started))
    service = McpService(store=store, policy=policy)
    result = service.queue_delay(principal=principal(), task_id="t-1")
    assert result["stale"] is True
    assert "stale" in result["reason"]
    assert "recent verified progress" in result["missing_measurements"]


# 2. A write action without mandate is refused, tied to the policy version --


def test_a_write_action_without_mandate_is_refused_with_policy_version():
    server = make_server()
    result = server.perform_action(claims=HUMAN, action=CREATE_PR, resource="repo/pr", task_id=None)
    assert result["allow"] is False
    assert result["policy_version"] == "2.1"
    assert result["reason"]
    assert result["actor"] == "human-1"


def test_the_refusal_is_logged_under_the_same_policy_event():
    store = make_store()
    policy = PolicyEngine(version="2.1", rules=RULES)
    service = McpService(store=store, policy=policy)
    service.perform_action(principal=principal(), action=CREATE_PR, resource="repo/pr", task_id="t-1")
    refused = [e for e in store.events if e.event_type == "access.refused" and e.task_id == "t-1"]
    assert len(refused) == 1
    assert refused[0].payload["policy_version"] == "2.1"
    assert refused[0].payload["actor"] == "human-1"


def test_an_allowed_write_action_is_reported_allow():
    worker = dict(HUMAN, actor_id="worker-1", role="worker")
    server = make_server()
    result = server.perform_action(claims=worker, action=PUBLISH_BRANCH, resource="branch/x", task_id=None)
    assert result["allow"] is True
    assert result["policy_version"] == "2.1"


# 3. Identity is verified; a model/subscription account alone grants nothing -


def test_a_model_account_alone_grants_nothing():
    model_claims = {
        "actor_id": "model-sub-9",
        "actor_type": "model",
        "verified": False,
        "organization_id": "o-1",
        "project_id": "p-1",
        "role": "observer",
    }
    with pytest.raises(IdentityDeniedError, match="model or subscription"):
        verify_identity(model_claims)


def test_missing_or_unverified_identity_is_denied_by_default():
    with pytest.raises(IdentityDeniedError):
        verify_identity(None)
    with pytest.raises(IdentityDeniedError, match="not verified"):
        verify_identity(dict(HUMAN, verified=False))
    with pytest.raises(IdentityDeniedError, match="actor_id"):
        verify_identity({k: v for k, v in HUMAN.items() if k != "actor_id"})


def test_an_unidentified_mcp_call_is_refused_at_the_entry():
    server = make_server()
    with pytest.raises(PermissionError, match="identity denied"):
        server.queue_delay(claims=None, task_id="t-1")


def test_a_verified_human_is_identified():
    principal = verify_identity(HUMAN)
    assert principal.actor_id == "human-1"
    assert principal.actor_type == "human"
    assert principal.in_scope(organization_id="o-1", project_id="p-1")
