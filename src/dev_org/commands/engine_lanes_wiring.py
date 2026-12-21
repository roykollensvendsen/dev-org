"""Build the loop's per-engine lanes from the settings (issue #2545).

The ``[lanes]`` table names a lane count per engine, for example four for
``claude-code`` and two for ``opencode``. An issue labelled
``engine:claude-code`` waits for a Claude Code lane; any other issue takes a
free lane of any engine, in the order the table names them. The
``[opencode]`` table's ``usd_per_day`` closes the OpenCode lanes once the
day's spend reaches it, until the next Oslo day, and the trace says why.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import settings
from dev_org.agents import engine_settings, engine_spend
from dev_org.core.board_loop.engine_lanes import EngineLanes

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Mapping

    from dev_org.core.board import BoardIssue

#: The engine a paid-by-token cap applies to.
OPENCODE = "opencode"
#: The label that pins an issue to Claude Code.
CLAUDE_LABEL = "engine:claude-code"


def pinned_engine(issue: BoardIssue) -> str | None:
    """``claude-code`` for an issue labelled so, else None: any engine may take it."""
    return "claude-code" if CLAUDE_LABEL in issue.labels else None


@dataclass
class SpendGate:
    """Whether OpenCode may start a delivery now, under its daily dollar cap."""

    cap_usd: float | None
    spent_today: Callable[[str], float]
    on_event: Callable[[str, dict[str, object]], None]
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    _told: set[str] = field(default_factory=set)

    def may_start(self, engine: str) -> bool:
        """False for OpenCode once today's spend has reached the cap; True otherwise."""
        if engine != OPENCODE or self.cap_usd is None:
            return True
        day = engine_spend.oslo_day(self.now())
        spent = self.spent_today(day)
        if spent < self.cap_usd:
            return True
        if day not in self._told:  # the trace says why once a day, not every look
            self._told.add(day)
            self.on_event(
                "loop.engine_capped",
                {
                    "engine": OPENCODE,
                    "day": day,
                    "spent_usd": spent,
                    "cap_usd": self.cap_usd,
                    "why": f"opencode spent {spent:.2f} USD today, at its cap of {self.cap_usd:.2f} USD; "
                    "no new opencode delivery starts until the next day in Oslo",
                },
            )
        return False


@dataclass
class Assignments:
    """Which engine each started issue got, for the delivery to run on."""

    engines: dict[str, str] = field(default_factory=dict)

    def record(self, issue: BoardIssue, engine: str) -> None:
        """Keep the engine the issue started on."""
        self.engines[str(issue.external_id)] = engine

    def engine_of(self, issue: BoardIssue) -> str | None:
        """The engine the issue started on, or None when no lane named one."""
        return self.engines.get(str(issue.external_id))


def build_engine_lanes(
    tables: Mapping[str, Mapping[str, object]],
    gate: SpendGate | None,
    assignments: Assignments,
) -> EngineLanes | None:
    """The loop's engine lanes from the ``lanes`` and ``opencode`` tables, or None without counts."""
    counts = engine_settings.lane_counts(tables.get("lanes", {}))
    if not counts:
        return None
    return EngineLanes(
        counts=counts,
        engine_for=pinned_engine,
        may_start=gate.may_start if gate is not None else (lambda _engine: True),
        on_assign=assignments.record,
    )


def spend_gate(
    opencode: Mapping[str, object],
    trace: Callable[[], list[dict[str, object]]],
    on_event: Callable[[str, dict[str, object]], None],
) -> SpendGate:
    """The OpenCode spend gate from the ``[opencode]`` table, reading the trace each look."""
    return SpendGate(
        cap_usd=engine_settings.opencode_usd_per_day(opencode),
        spent_today=lambda day: engine_spend.opencode_spend(trace(), day),
        on_event=on_event,
    )


def width(lanes: EngineLanes | None, otherwise: int) -> int:
    """The deliveries that run at once: every engine lane together, or ``otherwise``."""
    return otherwise if lanes is None else lanes.total()


def lane_args(
    args: argparse.Namespace,
    issue: BoardIssue,
    engine: str,
    on_event: Callable[[str, dict[str, object]], None],
) -> argparse.Namespace:
    """A copy of the arguments on the engine whose lane the issue took, the choice traced."""
    on_event(
        "loop.engine_chosen",
        {
            "external_id": issue.external_id,
            "title": issue.title,
            "engine": engine,
            "why": f"a free {engine} lane",
        },
    )
    return argparse.Namespace(**{**vars(args), "engine": engine})


@dataclass(frozen=True)
class WiredLanes:
    """The loop's engine lanes, or None, and the engine each started issue got."""

    lanes: EngineLanes | None
    assignments: Assignments

    def width(self, otherwise: int) -> int:
        """The deliveries that run at once: every engine lane together, or ``otherwise``."""
        return width(self.lanes, otherwise)

    def engine_of(self, issue: BoardIssue) -> str | None:
        """The engine the issue's lane named, or None to let the usual choice decide."""
        return self.assignments.engine_of(issue)


def from_settings(
    on_event: Callable[[str, dict[str, object]], None],
    trace_path: pathlib.Path,
) -> WiredLanes:
    """The engine lanes the project settings name; no lanes when they name no counts."""
    tables = {name: settings.settings_table(name) for name in ("lanes", OPENCODE)}
    gate = spend_gate(tables[OPENCODE], lambda: engine_spend.read_events(trace_path), on_event)
    assignments = Assignments()
    return WiredLanes(build_engine_lanes(tables, gate, assignments), assignments)


__all__ = [
    "Assignments",
    "SpendGate",
    "WiredLanes",
    "build_engine_lanes",
    "from_settings",
    "pinned_engine",
    "spend_gate",
]
