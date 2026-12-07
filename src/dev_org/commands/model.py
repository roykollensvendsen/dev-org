"""The ``model`` command: show how a delivery engine model is chosen."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service
from dev_org.cli_shell import usage

if TYPE_CHECKING:
    import argparse


def model(args: argparse.Namespace) -> int:
    """Show how a delivery's engine model is chosen (t-GH-208).

    An observation/set primitive: states the engine-model resolution a delivery
    uses — the explicit ``--model`` on the delivery verb if given, else the
    OpenCode config's model, else the engine default — and that the choice is
    recorded in the delivery's session. ``--model`` on ``deliver``/``work``
    sets the model for one delivery session; this command shows the rule and
    the nodes it applies to. Nothing here touches the board, the store, or the
    work.
    """
    target = getattr(args, "node", None)
    if target:
        try:
            service._validate_dispatch(target, None)
        except service.DeliveryError as error:
            raise usage(str(error), next_step="dev-org model --help") from error
    print("dev-org model: how a delivery's engine model is chosen")  # noqa: T201
    print("  --model <model>   set it for one delivery (recorded in the session)")  # noqa: T201
    print("  (none)            the OpenCode config model, else the engine default")  # noqa: T201
    print(f"  applies to nodes: {', '.join(service.DISPATCH_NODES)}")  # noqa: T201
    return 0
