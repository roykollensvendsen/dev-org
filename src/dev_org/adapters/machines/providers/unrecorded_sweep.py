"""End each rented machine that carries dev-org's mark but has no record (DEL-R57, issue #6662).

A crash between renting and recording leaves a machine nobody will end, and it
costs money until somebody notices. Each look asks the provider what runs now
and ends what dev-org made but does not know of. A machine without the mark is
somebody else's, and one with a record belongs to its delivery: both are left
alone (DEL-R36).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.foundation.state.trace_records.rented_rows import RETURN_FAILED, RETURNED, UNREAD

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

    from dev_org.adapters.machines.providers.sandbox_io import SandboxIO

    type OnEvent = Callable[[str, dict[str, object]], None]

#: Why the sweep ended a machine, as its event says it.
WHY = "it carries dev-org's mark, but dev-org has no record of renting it"


@dataclass
class UnrecordedSweep:
    """Ends one provider's marked machines that have no record, at each look.

    ``mark`` starts the name or key of every machine this dev-org makes, which
    is what the provider lists its running machines by.
    ``open_provider`` gives the provider, or None when none is set up, and
    ``recorded`` the names dev-org has a record of. Either one raises when it
    cannot be read, and then nothing is ended.
    """

    place: str
    mark: str
    open_provider: Callable[[], SandboxIO | None]
    recorded: Callable[[], Collection[str]]
    _unread: bool = field(default=False, init=False)
    _told: set[str] = field(default_factory=set, init=False)

    def __post_init__(self) -> None:
        """Refuse an empty mark, which every machine on the account would carry."""
        if not self.mark:
            msg = "a sweep needs the mark dev-org's own machines carry"
            raise ValueError(msg)

    def look(self, on_event: OnEvent) -> None:
        """End what has no record now; a provider that cannot be read is told of once."""
        try:
            provider = self.open_provider()
            lost = [] if provider is None else self._lost(provider)
        except Exception as error:  # noqa: BLE001 - an unread provider ends nothing and stops no loop
            if not self._unread:
                on_event(UNREAD, {"place": self.place, "why": str(error)})
            self._unread = True
            return
        self._unread = False
        if provider is not None:
            for name in lost:
                self._end(provider, name, on_event)

    def _lost(self, provider: SandboxIO) -> list[str]:
        """The marked machines that run without a record.

        The machines are listed before the records are read. A rental is
        recorded before its machine is made, so one that starts during the
        look is never taken for a lost one.
        """
        marked = provider.live(prefix=self.mark)
        if not marked:
            return []
        recorded = self.recorded()
        return [name for name in marked if name not in recorded]

    def _end(self, provider: SandboxIO, name: str, on_event: OnEvent) -> None:
        """End one machine; each outcome is told once, however many looks still find it."""
        kind, why = RETURNED, WHY
        try:
            provider.end(name)
        except Exception as error:  # noqa: BLE001 - one machine that does not end must not stop the rest
            kind, why = RETURN_FAILED, f"{WHY}; ending it failed: {error}"
        told = f"{kind} {name}"
        if told not in self._told:
            self._told.add(told)
            on_event(kind, {"place": self.place, "machine": name, "why": why})


__all__ = ["WHY", "UnrecordedSweep"]
