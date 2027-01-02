"""Build the loop's per-engine lanes from the settings (issue #2545).

The ``[lanes]`` table names a lane count per engine, for example four for
``claude-code`` and two for ``opencode``. An issue labelled
``engine:<name>`` waits for a lane of that engine (issue #4473, the rule is in
``engine_label``); any other issue takes a free lane of any engine, in the
order the table names them. The
``[opencode]`` table's ``usd_per_day`` closes the OpenCode lanes once the
day's spend reaches it, until the next Oslo day, and the trace says why.

A ``[lanes.<place>]`` table inside it asks for lanes on a rented place, on
top of the hub's own (issue #2575). The ``[lane_rules]`` table and the
attempts ledger decide which engine may take an issue that is not pinned
(issue #4472, ``engine_lane_rules``).
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop.engine_lanes import EngineLanes
from dev_org.core.board.loop.board_loop.out_of_credit import CreditWatch
from dev_org.entries.cli import engine_label
from dev_org.entries.cli.engine_label import pinned_engine
from dev_org.entries.cli.engine_lane_rules import LaneRules, LedgerReader
from dev_org.entries.commands.work import credit_wiring, rented_lanes
from dev_org.service import settings
from dev_org.service.delivery import engine_choice, engine_facts
from dev_org.service.delivery.attempts.dispatch import attempt_day, choose_lane_engine

if TYPE_CHECKING:
    import pathlib
    import types
    from collections.abc import Callable, Mapping, Sized

    from dev_org.core.board.loop.limits import Places
    from dev_org.entries.commands.work.credit_wiring import EngineErrors
    from dev_org.entries.commands.work.rented_lanes import RentedLanes
    from dev_org.model.board.board import BoardIssue

#: The engine a paid-by-token cap applies to.
OPENCODE = "opencode"
#: The hub's own lanes when the settings count no engine there: any engine, chosen as usual.
HUB_LANE = "hub"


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
        day = engine_facts.oslo_day(self.now())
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
    rules: Callable[[Mapping[str, int]], LaneRules] | None = None,
) -> EngineLanes | None:
    """The loop's engine lanes from the ``lanes`` and ``opencode`` tables, or None without counts.

    ``rules`` builds the written rules from the lane counts; without it every
    engine may take any issue that is not pinned (issue #4472).
    """
    counts = engine_facts.lane_counts(tables.get("lanes", {}))
    if not counts:
        return None
    lanes = EngineLanes(
        counts=counts,
        engine_for=pinned_engine,
        may_start=gate.may_start if gate is not None else (lambda _engine: True),
        on_assign=assignments.record,
    )
    if rules is None:
        return lanes
    written = rules(counts)

    def on_assign(issue: BoardIssue, engine: str) -> None:
        written.chosen(issue, engine)
        assignments.record(issue, engine)

    return replace(lanes, suits=written.suits, on_assign=on_assign)


def lane_rules(
    table: Mapping[str, object],
    ledger: pathlib.Path,
    on_event: Callable[[str, dict[str, object]], None],
) -> Callable[[Mapping[str, int]], LaneRules]:
    """The builder of the written lane rules from the ``[lane_rules]`` table and the attempts ledger."""
    limits = engine_facts.lane_limits(table)
    reader = LedgerReader(ledger)
    return lambda counts: LaneRules(limits=limits, counts=counts, failed=reader.failed, on_event=on_event)


def spend_gate(
    opencode: Mapping[str, object],
    trace_path: pathlib.Path,
    on_event: Callable[[str, dict[str, object]], None],
) -> SpendGate:
    """The OpenCode spend gate from the ``[opencode]`` table.

    One tally lives as long as the gate, so each look reads only the trace lines
    added since the last one, never the whole file per candidate issue (issue #3996).
    """
    return SpendGate(
        cap_usd=engine_facts.opencode_usd_per_day(opencode),
        spent_today=engine_facts.SpendTally(trace_path).spent,
        on_event=on_event,
    )


def width(lanes: EngineLanes | None, otherwise: int) -> int:
    """The deliveries that run at once: every engine lane together, or ``otherwise``."""
    return otherwise if lanes is None else lanes.total()


def lane_day(today: str | None) -> str:
    """The day the lane's attempt counts on: ``today`` when given, else today on this machine."""
    return today or attempt_day()


def chosen_lane_args(
    args: argparse.Namespace,
    issue: BoardIssue,
    engine: str | None,
    on_event: Callable[[str, dict[str, object]], None],
    day: str,
) -> argparse.Namespace:
    """The issue's arguments: its lane's engine, or the dispatch's choice without one (issue #6936)."""
    if engine is None:
        return choose_lane_engine(args, issue, on_event=on_event, today=day)
    return lane_args(args, issue, engine, on_event)


def lane_args(
    args: argparse.Namespace,
    issue: BoardIssue,
    engine: str,
    on_event: Callable[[str, dict[str, object]], None],
) -> argparse.Namespace:
    """A copy of the arguments on the engine whose lane the issue took, the choice traced.

    When the configured engine is away, ``args_for`` named why, and Claude Code's
    lane runs the issue on the simple model (issue #5312).
    """
    why, model = lane_choice(args, issue, engine)
    named = {"external_id": issue.external_id, "title": issue.title, "engine": engine, "why": why}
    on_event("loop.engine_chosen", {**named, "model": model})
    chosen = {"engine": engine, **({"claude_model": model} if model else {})}
    return argparse.Namespace(**{**vars(args), **chosen})


def lane_choice(args: argparse.Namespace, issue: BoardIssue, engine: str) -> tuple[str, str]:
    """Why the issue runs in a lane of ``engine``, and the model it runs on ("" is the default).

    The issue's model label and unfinished attempts pick the model (issue #5859);
    when the configured engine is away, the usual choice says why (issue #5312).
    """
    away = str(getattr(args, "engine_away", "") or "")
    choice = _choice_while_away(args, issue, away) if away else None
    if choice is not None and choice.engine == engine:
        return choice.why, choice.model
    model = engine_choice.lane_model(
        issue=str(issue.external_id),
        labels=issue.labels,
        engine=engine,
        ledger=engine_facts.engine_attempts_ledger(),
    )
    return f"a free {engine} lane" + (f", on {model}" if model else ""), model


def _choice_while_away(args: argparse.Namespace, issue: BoardIssue, away: str) -> engine_choice.EngineChoice:
    """The usual engine choice, told why the configured engine is away (issue #5312)."""
    return engine_choice.loop_engine_choice(
        issue=str(issue.external_id),
        labels=issue.labels,
        configured=engine_facts.configured_engine(args, settings.project_settings()),
        ledger=engine_facts.engine_attempts_ledger(),
        cap=engine_facts.claude_code_attempts_per_day(settings.claude_code_settings()),
        today=datetime.now().astimezone().date().isoformat(),
        unavailable=away,
    )


def with_rented(hub: EngineLanes, rented: RentedLanes) -> EngineLanes:
    """The hub's lanes with the rented ones after them, each under its own rule.

    An issue pinned to an engine takes that engine's lanes wherever they are.
    An engine on the owner's own login has none away from the hub (ADR-DEV-024).
    """

    def engine_of(name: str) -> str:
        lane = rented.lanes.get(name)
        return name if lane is None else lane.engine

    def may_start(name: str) -> bool:
        # OpenCode's daily cap counts wherever it runs.
        return hub.may_start(engine_of(name)) and rented.may_start(name)

    def on_assign(issue: BoardIssue, name: str) -> None:
        rented.assign(str(issue.external_id), name)
        if hub.on_assign is not None:
            hub.on_assign(issue, name)

    def suits(issue: BoardIssue, name: str) -> bool:
        # An engine's lane rules hold wherever it runs (issue #4472).
        return hub.suits(issue, engine_of(name))

    return EngineLanes(
        counts={**hub.counts, **rented.counts()},
        engine_for=hub.engine_for,
        may_start=may_start,
        on_assign=on_assign,
        suits=suits,
        hold=hub.hold,
        engine_of=engine_of,
        model_for=hub.model_for,
    )


def _on_hub_or_rented(rented: RentedLanes) -> Callable[[BoardIssue], str | None]:
    """The engine a pinned issue waits for when the hub's lanes run any engine.

    An engine without rented lanes runs in the hub's own, which the label
    then chooses the engine for.
    """
    away = {lane.engine for lane in rented.lanes.values()}

    def engine_for(issue: BoardIssue) -> str | None:
        pinned = pinned_engine(issue)
        return pinned if pinned is None or pinned in away else HUB_LANE

    return engine_for


@dataclass(frozen=True)
class WiredLanes:
    """The loop's engine lanes, or None, and the engine each started issue got."""

    lanes: EngineLanes | None
    assignments: Assignments
    rented: RentedLanes | None = None
    credit: tuple[CreditWatch, EngineErrors] | None = None

    def width(self, otherwise: int) -> int:
        """The deliveries that run at once: every engine lane together, or ``otherwise``."""
        return width(self.lanes, otherwise)

    def engine_of(self, issue: BoardIssue) -> str | None:
        """The engine the issue's lane named, or None to let the usual choice decide."""
        name = self.assignments.engine_of(issue)
        if self.rented is None or name is None:
            return name
        lane = self.rented.lanes.get(name)
        if lane is not None:
            return lane.engine
        return None if name == HUB_LANE else name

    def args_for(self, args: argparse.Namespace, issue: BoardIssue) -> argparse.Namespace:
        """The delivery's arguments, with ``--place`` named when its lane is on a rented place."""
        place = None if self.rented is None else self.rented.place_of(str(issue.external_id))
        extra = {} if place is None else {"place": place}
        away = self.configured_away(args)
        if away:
            extra["engine_away"] = away
        return argparse.Namespace(**{**vars(args), **extra}) if extra else args

    def configured_away(self, args: argparse.Namespace) -> str:
        """Why the configured engine takes no issue now, or "" when it may (issue #5312)."""
        if self.lanes is None:
            return ""
        configured = engine_facts.configured_engine(args, settings.project_settings())
        return self.lanes.away_why(configured) or ""

    def releasing[R](self, deliver: Callable[[BoardIssue], R]) -> Callable[[BoardIssue], R]:
        """``deliver`` giving back the issue's room, on the hub or a rented place, when it ends."""
        if self.credit is not None:  # an empty provider account closes its engine (issue #5262)
            deliver = credit_wiring.watching(deliver, *self.credit, self.engine_of)
        rented = self.rented
        if rented is None:
            return deliver

        def released(issue: BoardIssue) -> R:
            try:
                return deliver(issue)
            finally:
                rented.release(str(issue.external_id))

        return released

    def on_hub(self, everywhere: Callable[[], int]) -> Callable[[], int]:
        """How many deliveries use the hub's own room; all of them without rented lanes."""
        rented = self.rented
        return everywhere if rented is None else lambda: len(rented.hub.running)

    def places(self, hub: Callable[[], Places], held: Callable[[], Sized]) -> Callable[[], Places]:
        """The loop's places: the hub's, plus the rented lanes when there are any."""
        return hub if self.rented is None else self.rented.with_places(hub, held)


def from_settings(
    on_event: Callable[[str, dict[str, object]], None],
    trace_path: pathlib.Path,
    seams: types.ModuleType,
    *,
    at_once: int = 2,
    args: argparse.Namespace | None = None,
) -> WiredLanes:
    """The lanes the project settings name; no lanes when they name no counts.

    ``at_once`` is how many lanes the hub runs when only rented places are counted, and
    ``args`` may name the configured engine, which those lanes run. ``seams`` is the
    delivery wiring the caller composed, handed on to the rented places' gates.
    """
    tables = {name: settings.settings_table(name) for name in ("lanes", OPENCODE, "lane_rules")}
    gate = spend_gate(tables[OPENCODE], trace_path, on_event)
    assignments = Assignments()
    rules = lane_rules(tables["lane_rules"], engine_facts.engine_attempts_ledger(), on_event)
    lanes = build_engine_lanes(tables, gate, assignments, rules)
    hold = engine_label.hold_rule(args)
    credit = (CreditWatch(on_event), credit_wiring.EngineErrors(trace_path))
    credit[1].start_at_end()
    if lanes is not None:
        lanes = with_models(with_credit(replace(lanes, hold=hold), credit[0]), args or argparse.Namespace())
    rented = rented_lanes.from_settings(on_event, lambda: engine_facts.read_events(trace_path), seams)
    if rented is None:
        # The watch stays on without lanes: a provider refusal still pauses the loop (DEL-R20).
        return WiredLanes(lanes, assignments, credit=credit)
    hub = lanes or EngineLanes(
        counts={HUB_LANE: at_once},
        engine_for=_on_hub_or_rented(rented),
        may_start=gate.may_start,
        on_assign=assignments.record,
        hold=hold,
    )
    return WiredLanes(with_rented(with_credit(hub, credit[0]), rented), assignments, rented, credit)


def with_models(lanes: EngineLanes, args: argparse.Namespace) -> EngineLanes:
    """``lanes`` naming the model each picked issue runs on, as its delivery will (issue #5859)."""

    def model_for(issue: BoardIssue, engine: str) -> str:
        configured = engine_facts.configured_engine(args, settings.project_settings())
        away = {"engine_away": lanes.away_why(configured) or ""}
        return lane_choice(argparse.Namespace(**{**vars(args), **away}), issue, engine)[1]

    return replace(lanes, model_for=model_for)


def with_credit(lanes: EngineLanes, watch: CreditWatch) -> EngineLanes:
    """``lanes`` with an engine out of credit closed until its hourly probe (issue #5262)."""
    gate, assigned = lanes.may_start, lanes.on_assign

    def on_assign(issue: BoardIssue, engine: str) -> None:
        watch.started(lanes.engine_of(engine))
        if assigned is not None:
            assigned(issue, engine)

    return replace(
        lanes,
        may_start=lambda engine: watch.may_start(engine) and gate(engine),
        on_assign=on_assign,
        closed_why=watch.why_closed,
    )


__all__ = [
    "Assignments",
    "SpendGate",
    "WiredLanes",
    "build_engine_lanes",
    "from_settings",
    "lane_rules",
    "pinned_engine",
    "spend_gate",
    "with_rented",
]
