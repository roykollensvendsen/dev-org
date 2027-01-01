"""The ``model`` command: show how a delivery engine model is chosen."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.service.delivery.attempts import dispatch

if TYPE_CHECKING:
    import argparse


def model(args: argparse.Namespace) -> int:
    """Show how a delivery's engine model is chosen (issue #208, DEL-R41).

    An observation/set primitive: states the engine-model resolution a delivery
    uses — the explicit ``--model`` on the delivery verb if given, else the
    project settings' ``[project] model`` — and that the choice is recorded in
    the delivery's session. There is no fallback to the engine's own default:
    a delivery with neither is refused. ``--model`` sets the model for one
    delivery session only. Nothing here touches the board, the store, or the
    work.
    """
    target = getattr(args, "node", None)
    if target:
        try:
            dispatch._validate_dispatch(target, None)
        except DeliveryError as error:
            print(f"dev-org model: {error}")  # noqa: T201
            return 1
    print("dev-org model: how a delivery's engine model is chosen")  # noqa: T201
    print("  --model <model>   set it for one delivery (recorded in the session)")  # noqa: T201
    print("  (none)            [project] model in ~/.config/dev-org/config.toml")  # noqa: T201
    print("  no fallback       without either, a delivery is refused")  # noqa: T201
    print(f"  applies to nodes: {', '.join(dispatch.DISPATCH_NODES)}")  # noqa: T201
    return 0
