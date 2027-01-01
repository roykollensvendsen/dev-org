"""Context profiles: one program, one contract, three scopes (issue #211).

Epic #198, phase 3 (t-GH-211): the same dev-org program runs on the hub, on a
remote worker node, and inside a delivery session, and its authority and reach
follow *where* it runs and *which mandate* it holds — never which program it
is. These tests prove each profile's reach boundary and the shared channel
primitives, matching the issue's acceptance criteria:

- AC1: the program resolves its profile from environment/credentials and
  refuses an unverifiable context with a concrete diagnostic (never defaults
  to hub).
- AC2: direct-store helpers are unreachable from the node and session profiles
  (they refuse without hub credentials); a node and session reach the channel
  only through the control-plane API.
- AC3: a session profile exposes the mandate-limited subset of the same
  commands and a privileged command (deliver/merge/publish) is refused there
  with the mandate reason.
- AC4: the operator's hub profile and a session call the same primitive
  (send/inbox/thread) with the same result shape.
- AC5: a regression test proves each profile's reach boundary and one
  cross-profile flow (hub asks, session answers via the same primitive).
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.delivery.attempts.delivery_upkeep import sweep as delivery_workspace
from dev_org.core.run.sessions.message_channel import MessageChannel
from dev_org.entries.cli import privilege
from dev_org.entries.cli.cli_shell import CliError, Exit
from dev_org.foundation.state.messages import MessageInbox
from dev_org.foundation.state.models import Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support import issued_tokens
from dev_org.foundation.support import profile as pf
from dev_org.service.delivery import delivery_wiring
from dev_org.service.journal.follow import watch as follow_watch
from dev_org.service.journal.sinks import records as sinks_records

if TYPE_CHECKING:
    from collections.abc import Callable

_HUB = {"DEVORG_PG_DSN": "host=localhost port=5432 dbname=devorg", "DEVORG_CTRL_TOKEN": "hub-secret"}
_NODE = {"DEVORG_NODE_TOKEN": "node-secret"}
_SESSION = {"DEVORG_SESSION_TOKEN": "session-secret"}


@pytest.fixture(autouse=True)
def _issued_tokens() -> None:
    """Give the node and session real issued tokens in each test's own state folder."""
    _NODE["DEVORG_NODE_TOKEN"] = issued_tokens.issue("node", "node-1")
    _SESSION["DEVORG_SESSION_TOKEN"] = issued_tokens.issue("session", "ses-1", actor_id="human-1")


def test_a_present_but_wrong_node_or_session_token_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """A variable that is present but was never issued proves nothing (issue #271)."""
    _clear(monkeypatch)
    monkeypatch.setenv("DEVORG_NODE_TOKEN", "typed-node-secret")
    with pytest.raises(pf.ProfileError, match="DEVORG_NODE_TOKEN is not an issued"):
        pf.resolve_profile()
    _clear(monkeypatch)
    monkeypatch.setenv("DEVORG_SESSION_TOKEN", "typed-session-secret")
    with pytest.raises(pf.ProfileError, match="DEVORG_SESSION_TOKEN is not an issued"):
        pf.resolve_profile()
    issued_tokens.revoke("ses-1")
    monkeypatch.setenv("DEVORG_SESSION_TOKEN", _SESSION["DEVORG_SESSION_TOKEN"])
    with pytest.raises(pf.ProfileError):
        pf.resolve_profile()


def _clear(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear every dev-org credential/env marker so each test starts clean."""
    for key in ("DEVORG_PG_DSN", "DEVORG_CTRL_TOKEN", "DEVORG_NODE_TOKEN", "DEVORG_SESSION_TOKEN"):
        monkeypatch.delenv(key, raising=False)


# ---------------------------------------------------------------------------
# AC1 — profile resolution and the refusal of an unverifiable context
# ---------------------------------------------------------------------------


def test_resolve_profile_detects_hub_credential(monkeypatch: pytest.MonkeyPatch) -> None:
    """The hub is proven by an explicit store DSN *and* a control credential."""
    _clear(monkeypatch)
    monkeypatch.setenv("DEVORG_PG_DSN", _HUB["DEVORG_PG_DSN"])
    monkeypatch.setenv("DEVORG_CTRL_TOKEN", _HUB["DEVORG_CTRL_TOKEN"])
    assert pf.resolve_profile() == "hub"


def test_resolve_profile_detects_node_from_its_own_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """A node carries its own token and must not hold the operator's store DSN."""
    _clear(monkeypatch)
    monkeypatch.setenv("DEVORG_NODE_TOKEN", _NODE["DEVORG_NODE_TOKEN"])
    assert pf.resolve_profile() == "node"


def test_resolve_profile_detects_session_from_its_sandbox_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """A session sits in a sandbox: only its token, no organization secrets."""
    _clear(monkeypatch)
    monkeypatch.setenv("DEVORG_SESSION_TOKEN", _SESSION["DEVORG_SESSION_TOKEN"])
    assert pf.resolve_profile() == "session"


def test_unverifiable_context_is_refused_never_defaulted_to_hub(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty (or partial) environment is refused, never quietly treated as hub.

    AC1: a bare store DSN with no control credential, or no credential at all,
    must raise a concrete diagnostic — the hub is never a silent default.
    """
    _clear(monkeypatch)
    with pytest.raises(pf.ProfileError) as exc:
        pf.resolve_profile()
    message = str(exc.value)
    # The diagnostic names the concrete ways to establish a context.
    assert "DEVORG_CTRL_TOKEN" in message
    assert "DEVORG_NODE_TOKEN" in message
    assert "DEVORG_SESSION_TOKEN" in message
    assert "never defaulted to hub" in message or "never defaulted" in message

    # A store DSN alone does not prove a hub: no control credential, so no hub.
    monkeypatch.setenv("DEVORG_PG_DSN", _HUB["DEVORG_PG_DSN"])
    with pytest.raises(pf.ProfileError):
        pf.resolve_profile()


# ---------------------------------------------------------------------------
# AC2 — direct-store reach is hub-only; node/session go through the API
# ---------------------------------------------------------------------------


def test_hub_credentialed_is_true_only_for_the_hub(monkeypatch: pytest.MonkeyPatch) -> None:
    """``hub_credentialed`` is the single gate a store boundary applies first."""
    for env in (_HUB, _NODE, _SESSION):
        _clear(monkeypatch)
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        assert pf.hub_credentialed() is (env is _HUB)


def test_hub_credentialed_recognises_the_operator_shell_without_a_dsn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The operator's own hub shell reads the durable log without a manual DSN.

    Issue #245: after #211 gated direct-store reach on an explicit
    DEVORG_PG_DSN, `dev-org follow` said "unreachable" from the operator's
    shell even though the store was up, because the DSN was not exported.
    The operator's hub shell carries no node/session token and uses the
    documented default DSN; a node or session context still carries its own
    token and is refused.
    """
    _clear(monkeypatch)
    assert pf.hub_credentialed() is True  # the operator's hub shell, no tokens

    monkeypatch.setenv("DEVORG_NODE_TOKEN", "node-secret")
    assert pf.hub_credentialed() is False  # a node never reaches the store
    monkeypatch.delenv("DEVORG_NODE_TOKEN")

    monkeypatch.setenv("DEVORG_SESSION_TOKEN", "session-secret")
    assert pf.hub_credentialed() is False  # a session never reaches the store
    monkeypatch.delenv("DEVORG_SESSION_TOKEN")

    monkeypatch.setenv("DEVORG_PG_DSN", "host=localhost port=5433 dbname=other")
    assert pf.hub_credentialed() is True  # an explicit DSN is the strongest proof


def _connect_spy(monkeypatch: pytest.MonkeyPatch) -> Callable[..., object]:
    """Replace psycopg.connect so a reaching helper is observable."""
    calls: list[object] = []

    def spy(*args: object, **kwargs: object) -> object:
        calls.append((args, kwargs))
        msg = "test database is unreachable by design"
        raise cli.psycopg.OperationalError(msg)

    monkeypatch.setattr(cli.psycopg, "connect", spy)
    return calls


def test_store_helpers_refuse_without_hub_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Under a session (or node) profile no store helper opens the database.

    AC2: the direct-store helpers are unreachable from node/session. Each one
    returns None before any connection is attempted, so a session cannot read
    the operator's log.
    """
    _clear(monkeypatch)
    monkeypatch.setenv("DEVORG_SESSION_TOKEN", _SESSION["DEVORG_SESSION_TOKEN"])
    calls = _connect_spy(monkeypatch)
    assert cli._durable_store() is None  # noqa: SLF001
    assert cli.durable_events() is None
    assert follow_watch._durable_follow_batch(None) is None  # noqa: SLF001
    assert sinks_records.durable_event_sink() is None
    assert calls == [], "a session context opened a direct database connection"

    _clear(monkeypatch)
    monkeypatch.setenv("DEVORG_NODE_TOKEN", _NODE["DEVORG_NODE_TOKEN"])
    assert cli._durable_store() is None  # noqa: SLF001


def test_hub_profile_attempts_the_store_through_the_direct_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    """The hub is the only profile that reaches the store directly (AC2 control).

    With a believed hub credential the helper attempts a connection; the test
    database is unreachable so it still returns None, but the point is that the
    hub *did* reach the direct-store boundary — the boundary that is closed to
    node and session. The prober below proves the connection call happened.
    """
    _clear(monkeypatch)
    monkeypatch.setenv("DEVORG_PG_DSN", _HUB["DEVORG_PG_DSN"])
    monkeypatch.setenv("DEVORG_CTRL_TOKEN", _HUB["DEVORG_CTRL_TOKEN"])
    calls = _connect_spy(monkeypatch)
    got = cli._durable_store(read_only=True)  # noqa: SLF001
    assert got is None  # unreachable in CI, as designed
    assert calls, "a hub profile did not attempt its direct-store connection"


# ---------------------------------------------------------------------------
# AC3 — the session profile is a mandate-limited subset; privileged refused
# ---------------------------------------------------------------------------


def test_session_surface_is_a_mandate_limited_subset() -> None:
    """A session exposes the channel/read primitives but never delivery/merge/publish."""
    assert pf.allowed("session", "message")  # the send/inbox/thread channel
    assert pf.allowed("session", "session")  # read its own transcript
    assert pf.allowed("session", "follow")  # read the trace
    # The delivery/merge/publish surface is refused by mandate (AC3).
    assert not pf.allowed("session", "deliver")
    assert not pf.allowed("session", "work")
    assert not pf.allowed("session", "steer")
    assert not pf.allowed("session", "reconstruct")
    assert not pf.allowed("session", "sessions")


def test_node_can_run_but_not_administer_the_hub() -> None:
    """A node executes deliveries but not the hub's recovery/session administration."""
    assert pf.allowed("node", "deliver")
    assert pf.allowed("node", "work")
    assert pf.allowed("node", "steer")
    assert not pf.allowed("node", "reconstruct")
    assert not pf.allowed("node", "sessions")


def test_mandate_reason_names_the_command_and_the_context() -> None:
    """The refusal is concrete and auditable, not a blank 'denied'."""
    reason = pf.mandate_reason("session", "deliver")
    assert "deliver" in reason
    assert "session" in reason
    assert "hub profile" in reason


def test_cli_refuses_privileged_command_under_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """Delivering from a session context is refused with the mandate reason."""
    _clear(monkeypatch)
    monkeypatch.setenv("DEVORG_SESSION_TOKEN", _SESSION["DEVORG_SESSION_TOKEN"])
    with pytest.raises(CliError) as refusal:
        privilege.gate_privileged("deliver")
    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert "outside the session context mandate" in refusal.value.message
    assert "deliver" in refusal.value.message


def test_a_delivery_from_a_session_is_refused_before_its_run_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    """The service refuses ``deliver`` outside the mandate; the attempt's run never starts (issue #4489)."""
    _clear(monkeypatch)
    monkeypatch.setenv("DEVORG_SESSION_TOKEN", _SESSION["DEVORG_SESSION_TOKEN"])
    folders: list[str] = []
    monkeypatch.setattr(delivery_workspace, "attempt_tmp", folders.append)
    # The entry every delivery passes: ``dev-org deliver``, the work lanes and the loop's start.
    run_delivery = vars(delivery_wiring)["_run_delivery"]
    with pytest.raises(CliError) as refusal:
        run_delivery(argparse.Namespace(), external_id="GH-17")
    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert "deliver" in refusal.value.message
    # Refused before the attempt's own temporary folder is made, so nothing was written.
    assert folders == []


def test_hub_profile_is_not_refused_for_a_privileged_command(monkeypatch: pytest.MonkeyPatch) -> None:
    """The operator's hub profile runs the full surface (control for AC3)."""
    _clear(monkeypatch)
    monkeypatch.setenv("DEVORG_PG_DSN", _HUB["DEVORG_PG_DSN"])
    monkeypatch.setenv("DEVORG_CTRL_TOKEN", _HUB["DEVORG_CTRL_TOKEN"])
    assert privilege.gate_privileged("deliver") is None


# ---------------------------------------------------------------------------
# AC4 / AC5 — the shared primitives and one cross-profile flow
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _MessageShape:
    """The result shape a channel primitive returns, independent of profile."""

    event_type: str
    task_id: str
    causation_id: str | None
    payload_keys: tuple[str, ...]


def _primitive() -> tuple[MessageChannel, Task]:
    """A real MessageChannel on an in-memory store, as either profile would run it.

    Both the hub and a session drive this same primitive; the only difference is
    which store boundary produced it (specification 7.1) — the call and its
    result shape are identical, so nobody invents a separate surface for a
    session (section 10.1).
    """
    store = InMemoryStore()
    channel = MessageChannel(store=store, inbox=MessageInbox())
    task = Task(id="t-p", organization_id="o-1", project_id="p-1", title="profile flow")
    store.save_task(task)
    return channel, task


def _shape(event: object) -> _MessageShape:
    """The invariant result shape of one channel event (AC4)."""
    payload = event.payload  # type: ignore[attr-defined]
    return _MessageShape(
        event_type=event.event_type,  # type: ignore[attr-defined]
        task_id=event.task_id,  # type: ignore[attr-defined]
        causation_id=event.causation_id,  # type: ignore[attr-defined]
        payload_keys=tuple(sorted(payload.keys())),
    )


def test_hub_and_session_call_the_same_primitive_with_the_same_result_shape() -> None:
    """AC4: the operator and a session run the identical send/inbox/thread shape.

    ``ask`` (send) returns the same event type, task, and payload-key shape
    whether the caller is the hub or a session — the primitive is one contract.
    """
    hub_channel, hub_task = _primitive()
    session_channel, session_task = _primitive()

    hub_event = hub_channel.ask(
        task=hub_task, from_role="operator", to_role="worker", text="from the hub", message_id="p-hub"
    )
    session_event = session_channel.ask(
        task=session_task, from_role="worker", to_role="operator", text="from the session", message_id="p-ses"
    )

    assert _shape(hub_event) == _shape(session_event)
    # The thread and inbox primitives agree too.
    assert hub_channel.messages(hub_task.id)
    assert session_channel.messages(session_task.id)


def test_cross_profile_flow_hub_asks_and_session_answers_with_the_same_primitive() -> None:
    """AC5: the cross-profile exchange — hub asks, the session answers.

    Both sides use the same channel primitives (``ask`` then ``answer``), and
    the answer threads back to the question on the task's event log. This is
    the one cross-profile flow the issue asks a regression test to prove.
    """
    channel, task = _primitive()
    question = channel.ask(
        task=task, from_role="operator", to_role="worker", text="are the gates green?", message_id="f-q"
    )
    answer = channel.answer(
        task=task,
        from_role="worker",
        to_role="operator",
        text="yes, green",
        question_id=question.id,
        message_id="f-a",
    )

    # The answer flowed back on the same task timeline and threads to its
    # question — the same primitive an operator's hub profile and a session use.
    thread = [e.event_type for e in channel.messages(task.id)]
    assert thread == ["task.question", "task.answer"]
    assert answer.causation_id == question.id
    assert question.task_id == answer.task_id == task.id
