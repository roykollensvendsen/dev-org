"""How many lanes each engine gets, and whether an issue's engine has one free (issue #2498).

The settings may give each engine its own lane count, for example four for
Claude Code and two for DeepSeek through engy. The loop then starts an issue
only while the engine chosen for it runs fewer deliveries than its count, so
an issue for a full engine waits for a lane of that engine. Which engine an
issue runs on is the caller's decision, passed in as ``engine_for``: the core
knows only the engine's name, never how it works (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.core.board import BoardIssue


@dataclass(frozen=True)
class EngineLanes:
    """The lane count per engine name, and the caller's choice of engine per issue."""

    counts: Mapping[str, int]
    engine_for: Callable[[BoardIssue], str]

    def total(self) -> int:
        """Every engine's lanes together: the most deliveries that run at once."""
        return sum(max(0, count) for count in self.counts.values())

    def has_lane(self, issue: BoardIssue, running: Iterable[str]) -> bool:
        """Whether the engine chosen for ``issue`` runs fewer deliveries than its count.

        ``running`` names the engine of every delivery in flight. An engine
        the settings give no count has no lane, so its issue waits.
        """
        engine = self.engine_for(issue)
        busy = sum(1 for name in running if name == engine)
        return busy < self.counts.get(engine, 0)


__all__ = ["EngineLanes"]
