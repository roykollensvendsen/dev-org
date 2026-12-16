"""Where a delivery's engine session runs: the one small factory (issue #347).

The delivery entry builds the local engine from its registry entry, then asks
this factory where the session runs. ``local`` keeps the engine as it is; a
named node wraps it in the engine the caller hands in for that node (an ssh
``RemoteEngine`` today, a ``SandboxEngine`` for a rented room). The factory
never runs an engine locally in place of a refused node: it returns the
refusal as words, and the caller releases its lease and reports it.

The core still sees only the delivery contract; which engine meets it is
decided here and nowhere else.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.delivery import EngineAdapter

#: The node that keeps the engine session on this machine.
LOCAL_NODE = "local"


@dataclass(frozen=True)
class EngineChoice:
    """The engine a delivery runs, or the reason no engine runs at all."""

    engine: EngineAdapter | None
    refusal: str = ""


def choose_engine(
    *,
    local: EngineAdapter,
    node_id: str,
    remote_on: bool,
    switch: str,
    build_remote: Callable[[EngineAdapter, str], EngineAdapter | None],
) -> EngineChoice:
    """Pick the engine for ``node_id``; never fall back to a local run.

    A rented node costs money, so it is refused by name while ``remote_on``
    is false. A node whose engine cannot be built (``build_remote`` returns
    None) is a concrete blockage, refused the same way.
    """
    if not node_id or node_id == LOCAL_NODE:
        return EngineChoice(engine=local)
    if not remote_on:
        return EngineChoice(
            engine=None,
            refusal=(
                f"node {node_id} is switched off; a run on a rented node costs money "
                f"and stays off until {switch}=on is set; not running locally instead."
            ),
        )
    remote = build_remote(local, node_id)
    if remote is None:
        return EngineChoice(
            engine=None,
            refusal=(
                f"node {node_id} is not available for a remote dispatch; no ssh "
                "transport or no delegated engine; not running locally instead."
            ),
        )
    return EngineChoice(engine=remote)
