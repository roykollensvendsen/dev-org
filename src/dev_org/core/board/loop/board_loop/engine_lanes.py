"""How many lanes each engine gets, and whether an issue's engine has one free (issue #2498).

The settings may give each engine its own lane count, for example four for
Claude Code and two for DeepSeek through engy. The loop then starts an issue
only while the engine chosen for it runs fewer deliveries than its count, so
an issue for a full engine waits for a lane of that engine. Which engine an
issue runs on is the caller's decision, passed in as ``engine_for``: the core
knows only the engine's name, never how it works (ADR-DEV-012).

``engine_for`` may answer ``None``: the issue then takes a free lane of any
engine, in the order the counts name them (issue #2545). ``may_start`` lets
the caller close an engine for now, for example at a daily dollar cap, and
``on_assign`` tells the caller which engine a started issue got.
``suits`` lets the caller refuse an engine for an issue that is not pinned,
for example one too important or too large for it (issue #4472); the
refused issue waits for a lane of another engine. A pinned issue never asks
``suits``. ``hold`` names why an issue may start on no lane at all, for
example a label nobody can follow, and ``engine_of`` says which engine a lane
runs when lanes of one engine have several names (issue #4473).
``closed_why`` names why the caller closed an engine, such as an empty
provider account, so a waiting issue's reason says so (issue #5262).
:meth:`EngineLanes.away_why` says why an engine takes no issue at all now,
so the caller can run its work on another engine (issue #5312).
``model_for`` names the model an issue runs on in an engine's lane, as a
plain word for the pick's trace; the core never reads it (issue #5859).

The gate's answer depends on the engine and the moment, never on the issue,
and it can be slow to reach. :meth:`EngineLanes.for_look` gives one look a
copy that asks each engine's gate at most once, however many candidates the
look weighs; :meth:`EngineLanes.assign` on the original still asks afresh
when a delivery starts (issue #4053).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.model.board.board import BoardIssue


def _always(_engine: str) -> bool:
    return True


def _never(_engine: str) -> bool:
    return False


def _suits_any(_issue: BoardIssue, _engine: str) -> bool:
    return True


def _no_hold(_issue: BoardIssue) -> str | None:
    return None


def _own_name(lane: str) -> str:
    return lane


def _open(_engine: str) -> str | None:
    return None


def _no_model(_issue: BoardIssue, _engine: str) -> str | None:
    return None


@dataclass(frozen=True)
class EngineLanes:
    """The lane count per engine name, and the caller's choice of engine per issue."""

    counts: Mapping[str, int]
    engine_for: Callable[[BoardIssue], str | None]
    may_start: Callable[[str], bool] = _always
    on_assign: Callable[[BoardIssue, str], None] | None = None
    suits: Callable[[BoardIssue, str], bool] = _suits_any
    hold: Callable[[BoardIssue], str | None] = _no_hold
    engine_of: Callable[[str], str] = _own_name
    closed_why: Callable[[str], str | None] = _open
    model_for: Callable[[BoardIssue, str], str | None] = _no_model

    def total(self) -> int:
        """Every engine's lanes together: the most deliveries that run at once."""
        return sum(max(0, count) for count in self.counts.values())

    def lane_for(self, issue: BoardIssue, running: Iterable[str]) -> str | None:
        """The engine ``issue`` would start on now, or None when none has a free lane.

        ``running`` names the engine of every delivery in flight. An engine
        the settings give no count has no lane, so its issue waits. An issue
        that is not pinned takes only an engine ``suits`` allows, and an issue
        ``hold`` names a reason for takes none.
        """
        if self.hold(issue) is not None:
            return None
        busy = list(running)
        for lane in self._lanes_allowed(issue):
            if busy.count(lane) < self.counts[lane] and self.may_start(lane):
                return lane
        return None

    def _lanes_allowed(self, issue: BoardIssue) -> list[str]:
        """The lanes ``issue`` may take: its own engine's when it is pinned, else those that suit it."""
        pinned = self.engine_for(issue)
        if pinned is None:
            return [lane for lane in self.counts if self.suits(issue, lane)]
        return [lane for lane in self.counts if self.engine_of(lane) == pinned]

    def wait_reason(self, issue: BoardIssue, running: Iterable[str]) -> str | None:
        """Why ``issue`` starts on no lane now, for the trace; None when one is free for it."""
        held = self.hold(issue)
        if held is not None or self.has_lane(issue, running):
            return held
        pinned = self.engine_for(issue)
        if pinned is None:
            return self._closed_reason(self._lanes_allowed(issue)) or "it waits for a free engine lane"
        return self._closed_reason([pinned]) or f"it waits for a free {pinned} lane"

    def _closed_reason(self, lanes: list[str]) -> str | None:
        """Why the engines of ``lanes`` are closed, such as an empty account (issue #5262), or None."""
        reasons = [why for why in map(self.closed_why, dict.fromkeys(map(self.engine_of, lanes))) if why]
        return f"it waits: {'; '.join(reasons)}" if reasons else None

    def away_why(self, engine: str) -> str | None:
        """Why ``engine`` takes no issue now: it has no lane, or the caller closed it (issue #5312)."""
        if not any(self.engine_of(lane) == engine for lane in self.counts):
            return "has no lanes in the operator config"
        why = self.closed_why(engine)
        return f"is closed: {why}" if why else None

    def for_look(self) -> EngineLanes:
        """A copy for one look that asks each engine's gate at most once (issue #4053).

        The copy tells the caller nothing on assign: a start goes through the
        original, which asks the gate again.
        """
        answers: dict[str, bool] = {}
        gate = self.may_start

        def asked_once(engine: str) -> bool:
            if engine not in answers:
                answers[engine] = gate(engine)
            return answers[engine]

        return replace(self, may_start=asked_once, on_assign=None)

    def closed(self) -> EngineLanes:
        """A copy whose every engine is closed: no lane is free on it."""
        return replace(self, may_start=_never, on_assign=None)

    def has_lane(self, issue: BoardIssue, running: Iterable[str]) -> bool:
        """Whether some engine allowed for ``issue`` has a free lane."""
        return self.lane_for(issue, running) is not None

    def assign(self, issue: BoardIssue, running: Iterable[str]) -> str | None:
        """Choose the engine ``issue`` starts on, and tell the caller."""
        engine = self.lane_for(issue, running)
        if engine is not None and self.on_assign is not None:
            self.on_assign(issue, engine)
        return engine


__all__ = ["EngineLanes"]
