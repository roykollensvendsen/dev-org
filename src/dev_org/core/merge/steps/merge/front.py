"""The one door the merge commands use to reach GitHub (issue #3510, epic #3322).

A command never builds an adapter or a gateway itself. It asks this door for
the adapter of a repository and for a merge service over it; the composition
root (the loop wiring) decides which adapter that is and how its gateway is
wrapped, so the door and the command know only callables (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.merge.steps.merge.service import MergeService

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.merge.steps.merge.model import MergeGateway, MergeStateStore


@dataclass(frozen=True)
class MergeFront[Adapter]:
    """Open the adapter for a repository and the merge service over it.

    ``Adapter`` is whatever the composition root opens; the door never looks inside it.
    """

    open_adapter: Callable[[str], Adapter | None]
    gateway_for: Callable[[Adapter], MergeGateway]

    def adapter(self, repo: str) -> Adapter | None:
        """The adapter for ``repo``, or None when GitHub cannot be reached."""
        return self.open_adapter(repo)

    def service(
        self,
        adapter: Adapter,
        store: MergeStateStore,
        on_event: Callable[[str, dict[str, object]], None] | None = None,
        delivery_running: Callable[[str], bool] | None = None,
    ) -> MergeService:
        """The merge service over ``adapter``'s gateway and the durable ``store``.

        The loop's merge pass hands in ``delivery_running`` so a partial still
        being worked is never released (issue #3832); the command leaves it out.
        """
        gateway, running = self.gateway_for(adapter), delivery_running
        return MergeService(gateway=gateway, store=store, on_event=on_event, delivery_running=running)

    def disarm(self, repo: str, store: MergeStateStore) -> list[str]:
        """Disarm every live auto-merge in ``repo``; nothing when GitHub cannot be reached."""
        adapter = self.adapter(repo)
        if adapter is None:
            return []
        return self.service(adapter, store).disable()
