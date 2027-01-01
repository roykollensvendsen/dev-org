"""Every check a run on a rented TrajRL machine makes, made without renting one (issue #2853).

``dev-org deliver <issue> --place trajrl --dry-run`` lists what this module
finds. The checks are the real run's own: the settings and files come from
``trajrl_place.opening_steps``, and the price, the balance and the spending cap
from the same machine driver and guard a real run holds its cost with. A
real run stops at the first refusal; this goes on, so one look shows them all.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.sandbox.trajrl_adapter import TrajrlRun
from dev_org.adapters.machines.providers.spend import SpendRefused
from dev_org.adapters.machines.providers.trajrl import ProgramRefused
from dev_org.core.board.loop.limits import LimitsError
from dev_org.service.delivery.attempts import trajrl_place
from dev_org.service.delivery.attempts.trajrl_place import (
    NAME,
    CostTeller,
    PaidSandbox,
    PlaceRefused,
    guard_for,
    in_settings_words,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.adapters.machines.providers.spend import SpendGuard

#: What a check came to.
OK = "ok"
STOPS = "stops the run"
NOT_CHECKED = "not checked"


@dataclass(frozen=True)
class Check:
    """One check: its name, what it came to, and what was found or refused."""

    name: str
    state: str
    found: str


class _Look:
    """The checks made so far, and what each one that passed answered."""

    def __init__(self) -> None:
        self.checks: list[Check] = []
        self.found: dict[str, Any] = {}

    def take(self, name: str, ask: Callable[[], Any], needs: Sequence[str] = ()) -> None:
        """Make one check; one that needs an answer nobody has is listed as not checked."""
        lacking = [need for need in needs if need not in self.found]
        if lacking:
            self.checks.append(Check(name, NOT_CHECKED, f"it needs the {lacking[0]} first"))
            return
        try:
            answer = ask()
        except SpendRefused as refusal:
            self.checks.append(Check(name, STOPS, in_settings_words(refusal)))
        except (PlaceRefused, ProgramRefused, LimitsError) as refusal:
            self.checks.append(Check(name, STOPS, str(refusal)))
        else:
            self.found[name] = answer
            self.checks.append(Check(name, OK, _told(answer)))


def _told(answer: object) -> str:
    """An answer in words: the names in a list, else the answer itself."""
    if isinstance(answer, tuple):
        return ", ".join(map(str, answer))
    return str(answer)


def _tell_nobody() -> CostTeller:
    """A teller that writes nowhere: no machine is made here, so there is no cost to tell."""
    return CostTeller(external_id="", trace=lambda _row: None, comment=lambda _issue, _body: None)


@dataclass(frozen=True)
class Asked:
    """The run a dry run asks about: the ``[trajrl]`` settings, and what the command chose.

    ``engine_s`` tells how long the engine may work, which the cap depends on.
    """

    table: Mapping[str, object]
    engine: str
    model: str
    journal: object
    engine_s: Callable[[], int]


def before_renting(asked: Asked, *, first: Sequence[trajrl_place.Step] = ()) -> list[Check]:
    """Every check from the command to the renting, in the real run's order; it holds nothing.

    ``first`` is what the caller itself checks before it opens the place.
    """
    look = _Look()
    opening = trajrl_place.opening_steps(asked.table, engine=asked.engine, model=asked.model)
    for name, ask in (*first, *opening):
        look.take(name, ask)
    look.take("attempt time", asked.engine_s)
    _ask_trajrl(look, asked.journal)
    _ask_the_cap(look, asked.journal)
    return look.checks


def _guard(look: _Look, journal: object) -> SpendGuard:
    """The real run's guard; a refused cap was already listed, and counts as none here."""
    return guard_for(journal, look.found.get("daily cap", Decimal(0)))


def _ask_trajrl(look: _Look, journal: object) -> None:
    """The price and the balance, asked only through a program that may be driven."""
    found = look.found

    def sandbox() -> PaidSandbox:
        run = TrajrlRun(program=trajrl_place.program_from(found))
        return PaidSandbox(run, guard=_guard(look, journal), size=found["machine size"], told=_tell_nobody())

    driven = ("machine size", "pinned program", "sign-in date", "launch policies")
    look.take("hourly price", lambda: sandbox().price(), driven)
    look.take("balance", lambda: sandbox().covered(found["hourly price"]), (*driven, "hourly price"))


def _ask_the_cap(look: _Look, journal: object) -> None:
    """The journal every process counts in, and what the day's cap has left there."""

    def shared() -> str:
        _guard(look, journal).shared_journal(NAME)
        return "PostgreSQL, shared by every process"

    def room_left() -> Decimal:
        return _guard(look, journal).room_left(
            backend=NAME,
            rate_usd_per_hour=look.found["hourly price"],
            lifetime_s=trajrl_place.lease_seconds(look.found["attempt time"]),
        )

    look.take("spending journal", shared)
    needs = ("paid runs switch", "daily cap", "attempt time", "hourly price", "spending journal")
    look.take("money left today", room_left, needs)


__all__ = ["NOT_CHECKED", "OK", "STOPS", "Asked", "Check", "before_renting"]
