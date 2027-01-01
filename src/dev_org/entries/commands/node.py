"""The ``node`` command: list dispatch nodes and how a delivery runs on each."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts.delivery_door import DeliveryError
from dev_org.service.delivery.attempts import dispatch

if TYPE_CHECKING:
    import argparse


def node(args: argparse.Namespace) -> int:
    """List the dispatch nodes a delivery can run on, and how (t-GH-208).

    An observation primitive: ``dev-org node`` shows the three known execution
    sites — ``local``, ``targon``, ``hippius`` — and how a delivery on each
    runs (in place, or over the remote ssh transport). ``--node <name>``
    drills into one node and says what a delivery on it requires. Nothing here
    touches the board, the store, or the work; an unknown ``--node`` value is
    refused with a concrete diagnostic.
    """
    target = getattr(args, "node", None)
    if target:
        try:
            dispatch._validate_dispatch(target, None)
        except DeliveryError as error:
            print(f"dev-org node: {error}")  # noqa: T201
            return 1
        mode = dispatch._node_mode(target)
        if mode == "local":
            run = "runs the engine session on this machine"
            req = "the ACP engine session to run locally"
        else:
            run = f"runs the engine session over ssh on a rented TEE node ({target})"
            req = "an ssh transport to the node (a bittensor compute lease)"
        print(f"dev-org node: {target}")  # noqa: T201
        print(f"  {run}")  # noqa: T201
        print(f"  requires: {req}")  # noqa: T201
        print("  model: from --model, else [project] model in the project settings")  # noqa: T201
        return 0
    print(f"dev-org node: {len(dispatch.DISPATCH_NODES)} dispatch node(s) available")  # noqa: T201
    for name in dispatch.DISPATCH_NODES:
        print(f"  {name:<8} {('local run' if name == 'local' else 'remote run over ssh')}")  # noqa: T201
    return 0
