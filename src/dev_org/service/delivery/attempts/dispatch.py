"""Where an attempt's engine runs: on this machine or on a rented remote node.

The caller chooses the adapter (ADR-DEV-012), and the attempts are the caller
that starts an engine, so the choice of dispatch node lives beside them
(issue #2226). The builder of the concrete remote adapter, ``_remote_engine``,
lives here too (issue #2306), as does the delivery's durable lease,
``_delivery_lease`` (issue #2468). The attempts call both at call time from
this module, so a test replaces them here. The choice of engine for a board
lane's issue, ``choose_lane_engine``, lives here as well (issue #4932).
"""

from __future__ import annotations

import argparse
import contextlib
import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.adapters.agents.remote_engine import RemoteEngine, SSHRemoteTransport
from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.model.names.branches import delivery_branch
from dev_org.service import settings
from dev_org.service.delivery import engine_choice, engine_facts

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.model.board.board import BoardIssue

#: The dispatch nodes a delivery can run on (ADR-DEV-037; the documented
#: pair-matrix docs/cross-engine-cross-node-matrix.md). ``local`` runs the
#: engine session on this machine; ``targon`` and ``hippius`` run it over ssh
#: on a rented TEE worker node (bittensor compute). The list is the caller's
#: composition surface (ADR-DEV-012), never core knowledge of a transport.
DISPATCH_NODES: tuple[str, ...] = ("local", "targon", "hippius")

#: The environment switch that allows a delivery to run on a rented remote
#: node (issue #292). A rented node costs money, so remote runs stay off
#: until the operator sets this to ``on``; any other value is off.
REMOTE_DISPATCH_SWITCH = "DEVORG_REMOTE_DISPATCH"


def _node_mode(node: str) -> str:
    """How a delivery runs on a dispatch node: locally or over the remote ssh transport.

    ``local`` is this machine; ``targon`` and ``hippius`` are remote worker
    nodes reached through the remote-engine adapter's ssh transport (issue
    #201). This is the caller's composition choice, never core knowledge.
    """
    return "local" if node == "local" else "remote"


def _validate_dispatch(node: str, model: str | None) -> None:
    """Refuse an unknown dispatch node or model value with a concrete diagnostic.

    ``--node`` must name one of the known dispatch nodes and ``--model``, when
    given, must be non-empty and carry no whitespace; anything else is a
    concrete refusal before any lease is acquired or engine session starts, so
    a typo never silently falls back to a default (issue #208).
    """
    if node not in DISPATCH_NODES:
        message = f"unknown node {node!r}; expected one of {', '.join(DISPATCH_NODES)}"
        raise DeliveryError(message)
    if model is not None and (not model.strip() or any(part.isspace() for part in model)):
        message = f"the model {model!r} is not a single token"
        raise DeliveryError(message)


def _remote_dispatch_enabled() -> bool:
    """Whether the operator has switched remote dispatch on (issue #292).

    Off by default: a run on a rented node costs money, so it needs an
    explicit ``DEVORG_REMOTE_DISPATCH=on`` in the environment of the command.
    """
    return os.environ.get(REMOTE_DISPATCH_SWITCH, "") == "on"


def _delivery_lease(
    *, external_id: str, run_token: str, slug: str | None = None
) -> tuple[str, dict[str, object]]:
    """The delivery's durable lease: its stable claim key and claim.

    One stable claim per issue, acquired once at the delivery entry so a
    concurrent worker or a restart cannot start a second delivery for the same
    issue (issue #168). ``run_token`` is this run's fencing value; ownership
    of every external action is decided by the same durable lease. The claim
    is an operation in the journal, the same surface as ``start``/``open_pr``.

    ``claimed_at`` is the moment this run took the lease. A delivery killed
    mid-run (a connection drop, a crash) never releases its claim, so the
    store's ``try_claim_operation`` treats a claim older than the lease TTL
    as stale: a later, genuinely new run may take it over (issue #253). The
    timestamp is written here with the claim so the expiry is decided by the
    same durable record, never by an in-memory guess.
    """
    task_id = f"t-{external_id}"
    # The lease names the delivery branch it will make (delivery_branch,
    # GIT-E8), so dev-org's own record of the branch matches the branch the
    # runner creates: one issue, one branch, and dev-org pushes or deletes
    # only that branch (GIT-R2). The caller passes the issue's slug when it
    # has read the issue; otherwise the fallback ``issue`` still yields a
    # valid delivery branch name.
    claim_key = f"start-{task_id}"
    claim: dict[str, object] = {
        "operation_key": claim_key,
        "actor": "worker-1",
        "operation": "start",
        "payload": {"task_id": task_id, "branch": delivery_branch(external_id, slug=slug)},
        "status": "pending",
        "external_ref": None,
        "token": run_token,
        "claimed_at": datetime.now(UTC).isoformat(),
    }
    return claim_key, claim


def attempt_day() -> str:
    """Today's date on this machine, the day a Claude Code attempt counts on."""
    return datetime.now().astimezone().date().isoformat()


def choose_lane_engine(
    args: argparse.Namespace,
    issue: BoardIssue,
    *,
    on_event: Callable[[str, dict[str, object]], None],
    today: str | None = None,
) -> argparse.Namespace:
    """A copy of the arguments with this issue's engine, its choice traced.

    The trace's ``loop.engine_chosen`` names the engine and why it was chosen,
    including when the Claude Code cap sent the issue back to the configured one.
    It moved here from the work command (issue #4932).
    """
    choice = engine_choice.loop_engine_choice(
        issue=str(issue.external_id),
        labels=issue.labels,
        configured=engine_facts.configured_engine(args, settings.project_settings()),
        ledger=engine_facts.engine_attempts_ledger(),
        cap=engine_facts.claude_code_attempts_per_day(settings.claude_code_settings()),
        today=today or attempt_day(),
    )
    on_event(
        "loop.engine_chosen",
        {"external_id": issue.external_id, "title": issue.title, "engine": choice.engine, "why": choice.why},
    )
    return argparse.Namespace(**{**vars(args), "engine": choice.engine, "claude_model": choice.model})


def _remote_engine(*, delegate: object, node_id: str) -> RemoteEngine | None:
    """Wrap an engine adapter so its session runs on a remote node (issue #201).

    Returns a ``RemoteEngine`` bound to the given delegate engine and node, or
    None when the node cannot be dispatched (no usable ssh transport), so the
    delivery entry can report a concrete blockage instead of silently running
    locally. ``_dispatched_engine`` receives it as its builder.
    """
    # An unavailable transport is a blockage, never a silent local fallback.
    with contextlib.suppress(Exception):
        return RemoteEngine(delegate=delegate, transport=SSHRemoteTransport(), node_id=node_id)
    return None


def _dispatched_engine(
    args: argparse.Namespace,
    *,
    delegate: object,
    node_id: str,
    remote_engine: Callable[..., object | None],
) -> object | None:
    """The engine routed to a named remote node, or None with the reason printed.

    Two refusals, neither of which runs the engine locally instead. Remote
    runs are off until the operator switches them on (issue #292): a rented
    node costs money, so a switched-off node is refused by name before any
    transport is built. A switched-on node that cannot be dispatched (no ssh)
    is a concrete blockage (issue #201). The caller releases its lease.
    ``remote_engine`` is the service's builder of the concrete remote adapter.
    """
    verb = getattr(args, "command", "deliver") or "deliver"
    if not _remote_dispatch_enabled():
        print(  # noqa: T201
            f"dev-org {verb}: node {node_id} is switched off; a run on a rented "
            f"node costs money and stays off until {REMOTE_DISPATCH_SWITCH}=on is set; "
            "not running locally instead."
        )
        return None
    dispatched = remote_engine(delegate=delegate, node_id=node_id)
    if dispatched is None:
        print(  # noqa: T201
            f"dev-org {verb}: node {node_id} is not available for a remote dispatch; "
            "no ssh transport or no delegated engine; not running locally instead."
        )
    return dispatched
