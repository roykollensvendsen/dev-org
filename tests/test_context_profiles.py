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

import os
import subprocess
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org import profile as pf
from dev_org.cli_shell import CliError, Exit
from dev_org.core.message_channel import MessageChannel
from dev_org.state.messages import MessageInbox
from dev_org.state.models import Task
from dev_org.state.store import InMemoryStore

if TYPE_CHECKING:
    from collections.abc import Callable

_HUB = {"DEVORG_PG_DSN": "host=localhost port=5432 dbname=devorg", "DEVORG_CTRL_TOKEN": "hub-secret"}
_NODE = {"DEVORG_NODE_TOKEN": "node-secret"}
_SESSION = {"DEVORG_SESSION_TOKEN": "session-secret"}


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
        raise RuntimeError(msg)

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
    assert cli._durable_events() is None  # noqa: SLF001
    assert cli._durable_follow_batch(None) is None  # noqa: SLF001
    assert cli._durable_event_sink() is None  # noqa: SLF001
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


def test_an_unset_dsn_in_a_moved_home_never_reaches_the_live_hub(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unset DEVORG_PG_DSN in a test/verification (moved) home reaches no store.

    t-GH-727 AC2: the fixture moves the dev-org home (XDG_STATE_HOME), so this
    test stands in for a test run or a delivery verification that forgot to set
    DEVORG_PG_DSN. With no hub credential and no explicit DSN, the durable
    helpers must return None and never open a database connection — the live
    hub is not touched. A spied psycopg.connect that records a call would fail
    on the live DEFAULT_HUB_DSN, so the assertion below is that it is never
    called at all.
    """
    _clear(monkeypatch)
    calls = _connect_spy(monkeypatch)
    assert cli._durable_store() is None  # noqa: SLF001
    assert cli._durable_events() is None  # noqa: SLF001
    assert cli._durable_follow_batch(None) is None  # noqa: SLF001
    assert cli._durable_event_sink() is None  # noqa: SLF001
    assert calls == [], "an unset DSN in a moved home opened a database connection"


def test_a_subprocess_without_a_dsn_cannot_reach_the_live_hub() -> None:
    """A subprocess (a test child or verification check) inherits no live store.

    t-GH-727 AC3: a delivery's verification and a test that spawns a child run
    as plain subprocesses with dev-org's folders moved but DEVORG_PG_DSN unset.
    One such child that built a loop wrote ``loop.picked``/``loop.failed`` into
    the live log on 12 Dec. The moved home (set into the environment by the
    fixture) must be inherited by the child and refuse the live fallback there
    too, so the durable event sink comes back None instead of reaching the live
    hub.
    """
    probe = (
        "from dev_org import service; "
        "print('moved', service._dev_org_home_is_moved()); "
        "print('sink', service._durable_event_sink())"
    )
    env = dict(os.environ)
    for key in ("DEVORG_PG_DSN", "DEVORG_CTRL_TOKEN", "DEVORG_NODE_TOKEN", "DEVORG_SESSION_TOKEN"):
        env.pop(key, None)
    env.setdefault("XDG_STATE_HOME", "no-such-operator-place")  # a moved home, even if the fixture cleared it
    done = subprocess.run(
        [sys.executable, "-c", probe],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "moved True" in done.stdout
    assert "sink None" in done.stdout, "a verification subprocess reached a live durable store"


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
        cli._gate_privileged("deliver")  # noqa: SLF001
    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert "outside the session context mandate" in refusal.value.message
    assert "deliver" in refusal.value.message


def test_hub_profile_is_not_refused_for_a_privileged_command(monkeypatch: pytest.MonkeyPatch) -> None:
    """The operator's hub profile runs the full surface (control for AC3)."""
    _clear(monkeypatch)
    monkeypatch.setenv("DEVORG_PG_DSN", _HUB["DEVORG_PG_DSN"])
    monkeypatch.setenv("DEVORG_CTRL_TOKEN", _HUB["DEVORG_CTRL_TOKEN"])
    assert cli._gate_privileged("deliver") is None  # noqa: SLF001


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
