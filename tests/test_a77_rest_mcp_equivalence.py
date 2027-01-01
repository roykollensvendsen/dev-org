"""The same use case over REST and MCP with the same identity (A77).

Issue t-GH-95 (the REST/MCP identity and mandate delivery) maps to acceptance
test A77 in three acceptance criteria, one group below:

1. the same use case runs through REST and MCP with the same identity and
   mandate — a queue-delay insight and a write-action evaluation driven
   through ``RestService`` and ``McpServer``/``McpService`` with identical
   claims give identical results;
2. the WorkTracking and Persistence contracts run against two adapters with
   the same result — the ``Store`` contract is exercised against the
   in-memory adapter and (when a database is reachable) PostgreSQL, and the
   ``BoardAdapter`` work-tracking contract is exercised against the local
   file adapter and a deterministic in-memory board, with the same outcome;
3. importing a concrete adapter directly from the core module is refused —
   the gateway is the only path for external actions (section 3.1).
"""

from __future__ import annotations

import pathlib
import tempfile
from datetime import UTC, datetime, timedelta

import _pg
import psycopg
import pytest

from dev_org.adapters.gateway.clock import CLOCK_ENV
from dev_org.adapters.gateway.local import LocalBoard, LocalBoardAdapter
from dev_org.core.run.sessions.session_registry import SessionRegistry
from dev_org.entries.api.mcp import McpServer, McpService
from dev_org.entries.api.rest import RestService
from dev_org.foundation.policy import CREATE_PR, PUBLISH_BRANCH, PolicyEngine, Rule
from dev_org.foundation.state import PostgresStore
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support.identity import IdentityDeniedError, verify_identity

ROOT = pathlib.Path(__file__).parent.parent
CORE = ROOT / "src" / "dev_org" / "core"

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


def _stamp() -> datetime:
    """A fixed past instant, so insight sees a running, staffed attempt."""
    return datetime(2026, 11, 27, 9, 0, tzinfo=UTC)


def make_store() -> InMemoryStore:
    """A store holding one in-scope task and a running attempt (as A74)."""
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
    store.save_attempt(Attempt(id="a-1", task_id="t-1", status="running", started_at=_stamp()))
    store.append_event(
        Event(
            id="ev-1",
            event_type="task.progress",
            organization_id="o-1",
            project_id="p-1",
            task_id="t-1",
            attempt_id="a-1",
            source="acp",
            occurred_at=_stamp(),
            recorded_at=_stamp(),
            payload={"agent_reported": True, "text": "started the branch"},
        )
    )
    return store


#: How long after the last progress the shared clock stands (issue #2234).
IN_STATE = timedelta(hours=3, seconds=7)


def make_pair() -> tuple[RestService, McpService]:
    """One store and policy wired into the REST service and the MCP service."""
    store = make_store()
    policy = PolicyEngine(version="2.1", rules=RULES)
    return RestService(store=store, policy=policy), McpService(store=store, policy=policy)


def worker() -> dict[str, object]:
    """A verified worker identity with write mandate in the profile above."""
    return dict(HUMAN, actor_id="worker-1", role="worker")


# 1. The same use case through REST and MCP with the same identity ----------


def test_the_queue_delay_use_case_is_identical_through_rest_and_mcp(monkeypatch):
    # One fixed clock for both services, so a second boundary cannot split them.
    monkeypatch.setenv(CLOCK_ENV, (_stamp() + IN_STATE).isoformat())
    rest, mcp = make_pair()
    via_rest = rest.queue_delay(claims=HUMAN, task_id="t-1")
    via_mcp = mcp.queue_delay(principal=verify_identity(HUMAN), task_id="t-1")
    assert via_rest == via_mcp
    assert via_rest["found"] is True
    assert "status is running" in via_rest["reason"]
    assert via_rest["in_state_seconds"] == int(IN_STATE.total_seconds())


def test_the_write_action_use_case_is_identical_through_rest_and_mcp():
    rest, mcp = make_pair()
    # The same denied write over both entries gives the same refusal.
    denied_rest = rest.perform_action(claims=HUMAN, action=CREATE_PR, resource="repo/pr", task_id=None)
    denied_mcp = mcp.perform_action(
        principal=verify_identity(HUMAN), action=CREATE_PR, resource="repo/pr", task_id=None
    )
    assert denied_rest == denied_mcp
    assert denied_rest["allow"] is False
    assert denied_rest["policy_version"] == "2.1"
    # And the same mandated write is allowed over both.
    allowed_rest = rest.perform_action(claims=worker(), action=PUBLISH_BRANCH, resource="branch/x")
    allowed_mcp = mcp.perform_action(
        principal=verify_identity(worker()), action=PUBLISH_BRANCH, resource="branch/x"
    )
    assert allowed_rest == allowed_mcp
    assert allowed_rest["allow"] is True


def test_both_entries_share_one_identity_boundary_and_deny_the_same(monkeypatch):
    # One fixed clock for both entries, so a second boundary cannot split them.
    monkeypatch.setenv(CLOCK_ENV, (_stamp() + IN_STATE).isoformat())
    rest, mcp = make_pair()
    server = McpServer(service=mcp)
    # The observed role can read insight over both entries, identically.
    via_rest = rest.queue_delay(claims=HUMAN, task_id="t-1")
    assert via_rest == mcp.queue_delay(principal=verify_identity(HUMAN), task_id="t-1")
    assert via_rest["in_state_seconds"] == int(IN_STATE.total_seconds())
    # The shared verifier denies a model/subscription account for both entries:
    # the REST service and the MCP server both refuse it at the boundary.
    model = dict(HUMAN, actor_id="model-sub-9", actor_type="model")
    with pytest.raises(IdentityDeniedError):
        verify_identity(model)
    with pytest.raises(PermissionError, match="identity denied"):
        rest.queue_delay(claims=model, task_id="t-1")
    with pytest.raises(PermissionError, match="identity denied"):
        server.queue_delay(claims=model, task_id="t-1")


def test_identity_is_one_shared_function_not_two_copies():
    """The REST and MCP entries import the same verifier from dev_org.foundation.support.identity."""
    from dev_org.entries.api.mcp.identity import verify_identity as via_mcp  # noqa: PLC0415 - deliberately local
    from dev_org.entries.api.rest.service import verify_identity as via_rest  # noqa: PLC0415 - deliberately local
    from dev_org.foundation.support.identity import verify_identity as canonical  # noqa: PLC0415 - deliberately local, asserting shared identity

    assert via_mcp is canonical
    assert via_rest is canonical


def test_the_mcp_server_refuses_a_revoked_session():
    """A76: with a session registry bound, a revoked session is denied.

    The same human registers one session per client; revoking the MCP
    session denies the next MCP call immediately, while another client's
    session (the dashboard's) stays live. An unregistered session id is
    denied too.
    """
    _, mcp = make_pair()
    store = InMemoryStore()
    registry = SessionRegistry(store=store)
    server = McpServer(service=mcp, sessions=registry)
    mcp_session = registry.register(
        actor_id="human-1",
        actor_type="human",
        client_type="mcp",
        organization_id="o-1",
        project_id="p-1",
        role="observer",
    )
    dashboard_session = registry.register(
        actor_id="human-1",
        actor_type="human",
        client_type="dashboard",
        organization_id="o-1",
        project_id="p-1",
        role="observer",
    )
    live = dict(HUMAN, session_id=mcp_session.id)

    # A live session verifies.
    assert server.queue_delay(claims=live, task_id="t-1")["found"] is True

    # Revoking the MCP session denies the next call immediately.
    assert registry.revoke(mcp_session.id) is True
    with pytest.raises(PermissionError, match="revoked"):
        server.queue_delay(claims=live, task_id="t-1")

    # The dashboard session is untouched and still verifies.
    dashboard_live = dict(HUMAN, session_id=dashboard_session.id)
    assert server.queue_delay(claims=dashboard_live, task_id="t-1")["found"] is True

    # An unregistered session id is denied.
    with pytest.raises(PermissionError, match="not registered"):
        server.queue_delay(claims=dict(HUMAN, session_id="ses-none"), task_id="t-1")


# 2. The WorkTracking and Persistence contracts against two adapters --------


def _persistence_contract(store) -> dict[str, object]:
    """A short, deterministic Persistence sequence run against one adapter.

    Saves a task, reads it back, appends an event, and lists the ready tasks.
    Running the same sequence against two adapters yields the same internal
    model, which is the A77 contract claim.
    """
    store.save_task(
        Task(
            id="p-77",
            organization_id="o-1",
            project_id="p-1",
            external_id="1",
            title="contract task",
            priority="P1",
            status="Ready",
        )
    )
    store.append_event(
        Event(
            id="pe-77",
            event_type="task.progress",
            organization_id="o-1",
            project_id="p-1",
            task_id="p-77",
            source="probe",
            occurred_at=_stamp(),
            recorded_at=_stamp(),
        )
    )
    read_back = store.get_task("p-77")
    return {
        "title": read_back.title if read_back else None,
        "ready": len(store.ready_tasks("p-1")),
        "events": len(store.events_for_task("p-77")),
    }


def test_the_persistence_contract_runs_against_two_adapters_with_the_same_result(pg_test_dsn: str | None):
    """The Store contract yields the same result on the in-memory adapter and PostgreSQL."""
    in_memory = _persistence_contract(InMemoryStore())
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping the persistence second-adapter arm")
    try:
        conn = psycopg.connect(pg_test_dsn)
    except Exception:  # noqa: BLE001 - a missing database skips the PostgreSQL arm
        pytest.skip("PostgreSQL is not reachable; skipping the persistence second-adapter arm")

    try:
        store = PostgresStore(conn)
        # TRUNCATE goes through the guard and runs only on the disposable
        # database, never the operational devorg (t-GH-166).
        _pg.wipe_connection(conn, expected=_pg.dbname_of(pg_test_dsn))
        assert _persistence_contract(store) == in_memory
    finally:
        conn.close()


def _work_tracking_contract(board, external_id: str) -> dict[str, object]:
    """One BoardAdapter work-tracking sequence, run against any adapter.

    Updates only owned fields, then reads the issue back (the common work
    model) and lists the changes. The same sequence against two adapters
    gives the same result (A77).
    """
    board.update_issue(external_id, {"state": "In progress", "title": "started on it"})
    board.update_issue(external_id, {"state": "In review"})
    issue = board.read_issue(external_id)
    return {
        "state": issue["state"],
        "title": issue["title"],
        "fetched": [change["external_id"] for change in board.fetch_changes()],
    }


def test_the_work_tracking_contract_runs_against_two_adapters_with_the_same_result():
    """The BoardAdapter contract yields the same result on local files and in memory."""

    # Two concrete adapters: the local file adapter and a deterministic
    # in-memory board, both behind the same BoardAdapter contract (section 4).
    # Each returns the same common work model shape, so the shared sequence
    # yields equal results.
    class InMemoryBoard:
        """A deterministic board behind the ``BoardAdapter`` contract."""

        def __init__(self) -> None:
            self.issues: dict[str, dict[str, object]] = {}
            self._revision: dict[str, int] = {}

        def fetch_changes(self) -> list[dict[str, object]]:
            return [
                self.read_issue(external_id)
                for external_id, issue in self.issues.items()
                if issue.get("state") != "Done"
            ]

        def read_issue(self, external_id: str) -> dict[str, object]:
            try:
                issue = self.issues[external_id]
            except KeyError:
                raise KeyError(external_id) from None
            labels = issue.get("labels")
            return {
                "external_id": external_id,
                "revision": str(issue.get("revision", "")),
                "title": issue.get("title", ""),
                "state": issue.get("state", ""),
                "labels": list(labels) if isinstance(labels, list) else [""],
                "body": issue.get("body") or "",
            }

        def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
            current = self.issues.get(external_id, {})
            merged = {**current, **fields, "external_id": external_id}
            self._revision[external_id] = self._revision.get(external_id, 0) + 1
            merged["revision"] = str(self._revision[external_id])
            self.issues[external_id] = merged

    in_memory = InMemoryBoard()
    local = LocalBoardAdapter(board=LocalBoard(tempfile.mkdtemp(prefix="dev-org-a77-")))

    assert _work_tracking_contract(in_memory, "t-77") == _work_tracking_contract(local, "t-77")


# 3. Importing a concrete adapter from the core is refused ------------------


def test_core_cannot_import_a_concrete_adapter_so_the_gateway_is_the_only_path():
    """No core module may import a concrete board/PR/agent adapter (A77, 3.1).

    A direct import would let the core reach an external target without going
    through the gateway's mandate and ownership enforcement. The guard in
    ``tests/test_architecture.py`` is the mechanism; this pins the A77 clause
    explicitly for the delivery record.
    """
    concrete = (
        "dev_org.adapters.gateway.github",
        "dev_org.adapters.gateway.redmine",
        "dev_org.adapters.gateway.local",
        "dev_org.adapters.gateway.outside_agents",
        "dev_org.adapters.agents.acp",
        "dev_org.adapters.agents.claude_code",
        "dev_org.adapters.agents.codex_adapter",
        "dev_org.adapters.agents.http_adapter",
    )
    offenders: list[str] = []
    for path in CORE.glob("*.py"):
        text = path.read_text()
        offenders.extend(f"{path.name}: references {target}" for target in concrete if target in text)
    assert not offenders, (
        "the core must depend only on contracts; a direct import of a concrete "
        "adapter would bypass the gateway (A77, section 3.1): " + ", ".join(offenders)
    )
