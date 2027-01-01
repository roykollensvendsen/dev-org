"""Gives back the TrajRL machines a process that died left running (issue #3084).

The trace rows that say which machines run now are read in
``dev_org.foundation.state.trace_records.rented_rows`` (issue #6439); this module ends the
machines those rows name, when the next loop starts.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.foundation.state.trace_records.rented_rows import RETURNED

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from dev_org.adapters.machines.providers.sandbox_io import SandboxIO

RETURN_FAILED = "place.return_failed"


def give_back(
    machines: Iterable[str], place: str, driver: SandboxIO, on_event: Callable[[str, dict[str, object]], None]
) -> None:
    """End each machine; one that does not end stays listed, because it still costs money."""
    for name in machines:
        payload: dict[str, object] = {"place": place, "machine": name}
        try:
            if name in driver.live(prefix=name):
                driver.end(name)
        except Exception as error:  # noqa: BLE001 - one machine that does not end must not stop the loop
            on_event(RETURN_FAILED, {**payload, "why": str(error)})
        else:
            on_event(RETURNED, {**payload, "why": "left by a process that is gone"})


__all__ = ["give_back"]
