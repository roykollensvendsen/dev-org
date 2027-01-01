"""The pictures of a project's tabs wait for each tab's document (issue #3271).

The full suite once drew a tab still reading, so two runs of the pictures
differed; a reader slowed past the old fixed wait shows the same thing.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from dev_org.entries.tui import shots, shots_tabs

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import pytest

#: Longer than the fixed wait the pictures used to trust.
SLOW_S = 1.5


def _slowed(read: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """The reader ``read``, answering as late as a busy machine might."""

    async def slow(*args: object) -> Any:
        await asyncio.sleep(SLOW_S)
        return await read(*args)

    return slow


def test_a_slow_tab_is_drawn_with_its_document_like_a_quick_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each tab's picture is the same whether its document came at once or late."""
    quick = shots.take_tabs()
    for name in ("read_quality", "read_stats", "read_upkeep"):
        monkeypatch.setattr(shots_tabs, name, _slowed(getattr(shots_tabs, name)))
    assert shots.take_tabs() == quick
