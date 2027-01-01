"""The doctor's warning when kept folders take too much of the free disk (issue #5257).

On 27 December the keep tree grew to 36 GB in a day, ``/home`` fell to 1 GB
free, and the blockage check stopped the rig before anybody saw it coming.
This warning speaks earlier: when the kept folders take more than a share of
the disk that is still free, it says so and names the largest days, so an
operator can look at those days before the disk fills.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from dev_org.core.board.loop.keep import KeptItem

#: The share of the free disk the kept folders may take before doctor warns.
DEFAULT_SHARE = 0.25

#: How many of the largest days the warning names.
_DAYS_SHOWN = 3


def day_sizes(items: Iterable[KeptItem]) -> list[tuple[str, int]]:
    """The bytes kept on each day, largest first (the day is the kept folder's parent)."""
    sizes: dict[str, int] = {}
    for item in items:
        day = item.path.parent.name
        sizes[day] = sizes.get(day, 0) + item.bytes
    return sorted(sizes.items(), key=lambda pair: (-pair[1], pair[0]))


def space_warning(
    items: list[KeptItem],
    free_bytes: int,
    human: Callable[[int], str],
    share: float = DEFAULT_SHARE,
) -> str | None:
    """A warning when the kept folders take more than ``share`` of the free disk, else None."""
    total = sum(item.bytes for item in items)
    if total <= free_bytes * share:
        return None
    largest = ", ".join(f"{day} ({human(size)})" for day, size in day_sizes(items)[:_DAYS_SHOWN])
    return (
        f"warning: the kept folders take {human(total)}, more than {share:.0%} of the "
        f"{human(free_bytes)} still free; the largest days are {largest}"
    )


__all__ = ["DEFAULT_SHARE", "day_sizes", "space_warning"]
