"""Run one delivery on a rented TrajRL machine, under the owner's daily cap (issue #349).

``dev-org deliver <issue> --place trajrl`` comes here for its engine. The
place refuses the run by name when a paid run is not switched on, has no cap
or has spent it, and never falls back to a local run (specification 7.2).
``PaidSandbox`` holds each machine against the cap before it is made, and
tells its cost once it has ended.
"""

from __future__ import annotations

import contextlib
import os
import signal
import threading
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.sandbox import room
from dev_org.adapters.agents.sandbox.engine import RoomFiles, SandboxEngine, SandboxTimes
from dev_org.adapters.agents.sandbox.trajrl_adapter import (
    COVER_HOURS,
    TrajrlAdapter,
    TrajrlRun,
    _machine_name,
    removal,
)
from dev_org.adapters.machines.providers.sandbox_io import SandboxSpec
from dev_org.adapters.machines.providers.spend import (
    CAP_SETTING,
    GO_SWITCH,
    Reservation,
    SpendGuard,
    SpendRefused,
)
from dev_org.adapters.machines.providers.trajrl import (
    PINNED_SHA256,
    PinnedProgram,
    ProgramRefused,
    verify_pinned,
    verify_policies,
    verify_sign_in,
)
from dev_org.foundation.state import forms
from dev_org.foundation.state.trace_records import rented_rows
from dev_org.model.contracts.adapter_contracts.engine import EngineError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

NAME = rented_rows.NAME
#: The digest of the program a machine may be driven with.
ACCEPTED_SHA256 = PINNED_SHA256
#: The sizes a machine may have; TrajRL itself names each one's price (issue #2852).
SIZES = ("small", "medium", "large")
#: Seconds beside the engine's own: setting the machine up, moving the bundles, and to spare.
SETUP_S = 600
GIT_S = 120
SPARE_S = 60
MODEL_HOSTS = {"engy": "https://api.engy.ai/v1"}


class PlaceRefused(Exception):  # noqa: N818 - named for what it says
    """The place cannot take this delivery; the message says why."""


@dataclass(frozen=True)
class Place:
    """What the settings and the owner's files say about running on TrajRL."""

    cap: Decimal
    size: str
    key_file: Path
    passphrase_file: Path
    program: PinnedProgram
    model: str
    upstream: str


def _cap(table: Mapping[str, object]) -> Decimal:
    """The ``[trajrl] usd_per_day`` cap, or a refusal; there is no default."""
    try:
        cap = Decimal(str(table.get("usd_per_day")))
    except InvalidOperation:
        cap = Decimal(0)
    if not cap.is_finite() or cap <= 0:
        msg = "a run on trajrl needs a daily cap in dollars: set usd_per_day under [trajrl] in the settings"
        raise PlaceRefused(msg)
    return cap


def _program(table: Mapping[str, object]) -> Path:
    """The path of dev-org's ``trajrl`` copy, refused unless it is the pinned one."""
    path = Path(str(table.get("program") or "~/.local/bin/trajrl")).expanduser()
    try:
        verify_pinned(PinnedProgram(path=path, sha256=ACCEPTED_SHA256))
    except (ProgramRefused, ValueError) as error:
        msg = f"{error}; program under [trajrl] names the copy to use"
        raise PlaceRefused(msg) from error
    return path


def driver(table: Mapping[str, object]) -> TrajrlAdapter:
    """What can end a machine another process rented, or ``PlaceRefused``; it rents nothing."""
    return TrajrlAdapter(TrajrlRun(program=PinnedProgram(path=_program(table), sha256=ACCEPTED_SHA256)))


def _sign_in(table: Mapping[str, object]) -> datetime:
    """When the sign-in ends, refused when it is not told or has passed."""
    expires = table.get("sign_in_expires_at")
    if not isinstance(expires, datetime) or expires.tzinfo is None:
        msg = "set sign_in_expires_at under [trajrl] to the sign-in's last date and time, with its zone"
        raise PlaceRefused(msg)
    try:
        verify_sign_in(expires, now=datetime.now().astimezone())
    except ProgramRefused as error:
        raise PlaceRefused(str(error)) from error
    return expires


def _policies(table: Mapping[str, object]) -> tuple[str, ...]:
    """The measured launch policies, refused when there is none."""
    policies = table.get("launch_policies")
    names = tuple(map(str, policies)) if isinstance(policies, list) else ()
    try:
        verify_policies(names)
    except ProgramRefused as error:
        msg = f"{error}: set launch_policies under [trajrl]"
        raise PlaceRefused(msg) from error
    return names


def _private_file(path: Path, what: str) -> Path:
    """The file holding a secret, refused when missing or readable by others."""
    if not path.is_file() or path.stat().st_mode & 0o077:
        msg = f"the {what} must be in {path}, readable by its owner only (mode 600)"
        raise PlaceRefused(msg)
    return path


def _passphrase_file(table: Mapping[str, object]) -> Path:
    """The file with the disk key's passphrase; nobody is there to type it when a machine starts."""
    named = table.get("passphrase_file")
    if not named:
        msg = "set passphrase_file under [trajrl] to the file with the disk key's passphrase"
        raise PlaceRefused(msg)
    return _private_file(Path(str(named)).expanduser(), "disk key's passphrase")


def _engine(engine: str) -> str:
    """The engine, refused unless it is the one that runs there."""
    if engine != "opencode":
        msg = f"only the opencode engine runs on trajrl, not {engine}"
        raise PlaceRefused(msg)
    return engine


def _go() -> str:
    """The switch for paid runs, refused unless it is on."""
    if os.environ.get(GO_SWITCH, "") != "on":
        msg = f"a run on trajrl costs money and stays off until {GO_SWITCH}=on is set"
        raise PlaceRefused(msg)
    return "on"


def _size(table: Mapping[str, object]) -> str:
    """The machine's size, refused when TrajRL has no such size."""
    size = str(table.get("size") or "large")
    if size not in SIZES:
        msg = f"unknown trajrl size {size!r}; expected one of {', '.join(SIZES)}"
        raise PlaceRefused(msg)
    return size


def _upstream(table: Mapping[str, object], model: str) -> str:
    """The address the model answers at, refused when none is known."""
    upstream = str(table.get("model_url") or MODEL_HOSTS.get(model.partition("/")[0], ""))
    if not upstream:
        msg = f"no address is known for the model {model!r}: set model_url under [trajrl]"
        raise PlaceRefused(msg)
    return upstream


#: One check before renting: what it is called, and the question that answers or refuses.
type Step = tuple[str, Callable[[], Any]]


def opening_steps(table: Mapping[str, object], *, engine: str, model: str) -> tuple[Step, ...]:
    """The checks of the settings and the owner's files, in the order a run makes them.

    A real run (``open_place``) and a dry run (``trajrl_checks``) both walk
    this list, so a check added here is made by both.
    """
    return (
        ("engine", lambda: _engine(engine)),
        ("paid runs switch", _go),
        ("daily cap", lambda: _cap(table)),
        ("machine size", lambda: _size(table)),
        ("model address", lambda: _upstream(table, model)),
        ("model key file", lambda: _private_file(forms.sandbox_key_path(), "model key")),
        ("passphrase file", lambda: _passphrase_file(table)),
        ("pinned program", lambda: _program(table)),
        ("sign-in date", lambda: _sign_in(table)),
        ("launch policies", lambda: _policies(table)),
    )


def place_from(found: Mapping[str, Any], *, model: str) -> Place:
    """The place, from what every check in ``opening_steps`` answered."""
    return Place(
        cap=found["daily cap"],
        size=found["machine size"],
        key_file=found["model key file"],
        passphrase_file=found["passphrase file"],
        program=program_from(found),
        model=model,
        upstream=found["model address"],
    )


def program_from(found: Mapping[str, Any]) -> PinnedProgram:
    """The program that drives a machine, from what its three checks answered."""
    return PinnedProgram(
        path=found["pinned program"],
        sha256=ACCEPTED_SHA256,
        sign_in_expires_at=found["sign-in date"],
        launch_policies=found["launch policies"],
    )


def open_place(table: Mapping[str, object], *, engine: str, model: str) -> Place:
    """Everything a run on TrajRL needs, or ``PlaceRefused`` before anything has started."""
    steps = opening_steps(table, engine=engine, model=model)
    return place_from({name: ask() for name, ask in steps}, model=model)


class PaidSandbox(TrajrlAdapter):
    """A TrajRL sandbox whose every machine is held against the cap, and whose cost is told."""

    def __init__(
        self,
        run: TrajrlRun,
        *,
        guard: SpendGuard,
        size: str,
        told: CostTeller,
    ) -> None:
        """Keep the program, the guard, the machines' size and who is told how a machine ended."""
        super().__init__(run)
        self.guard, self.size, self.told = guard, size, told
        self._held: Reservation | None = None
        self._rooms = 0

    def price(self) -> Decimal:
        """Dollars an hour TrajRL names now for this size, or a refusal."""
        rate = self.hourly_price(self.size)
        if rate is None:
            msg = f"TrajRL names no hourly price for a {self.size} machine, so none is rented"
            raise SpendRefused(msg)
        return rate

    def covered(self, rate: Decimal) -> Decimal:
        """The balance, refused when TrajRL would not start one more machine at ``rate`` on it."""
        credit = self.credit()
        if credit is None:
            msg = "TrajRL does not say what the balance is, so no machine is rented"
            raise SpendRefused(msg)
        needed = (credit.burn_per_hour + rate) * COVER_HOURS
        if credit.balance < needed:
            msg = (
                f"the TrajRL balance is {credit.balance} USD, and a {self.size} machine starts only when "
                f"it covers {COVER_HOURS} hours of every running machine, {needed} USD"
            )
            raise SpendRefused(msg)
        return credit.balance

    def hold(self, *, key: str, lifetime_s: int) -> None:
        """Reserve the next machine's worst cost at the price TrajRL names now, unless already held."""
        if self._held is None:
            rate = self.price()
            self.covered(rate)
            self._held = self.guard.reserve(
                backend=NAME,
                key=f"{key}-{self._rooms}",
                rate_usd_per_hour=rate,
                lifetime_s=lifetime_s,
            )
            self._rooms += 1

    def create(self, *, spec: SandboxSpec, idempotency_key: str) -> str:
        """Hold the cost, then make the machine; a failed create settles as unknown."""
        try:
            self.hold(key=idempotency_key, lifetime_s=spec.lifetime_s)
        except SpendRefused as error:
            raise EngineError(error.reason) from error
        key = f"{idempotency_key}-{self._rooms}"
        # Written first: a process killed while TrajRL makes the machine must not leave it unknown.
        self.told.rented(_machine_name(key))
        try:
            return super().create(spec=spec, idempotency_key=key)
        except BaseException as failure:
            self._settle_failed_create(_machine_name(key), failure)
            raise

    def _settle_failed_create(self, name: str, failure: BaseException) -> None:
        """Tell of a machine that failed to start, by name when it was made and could not be removed."""
        left: list[str] = []
        with contextlib.suppress(Exception):  # the create's own failure is the one to report
            left = self.live(prefix=name)
        if not left:
            self.told.returned(name)
            self._settle("that failed to start", None, tell=self.told)
            return
        self._settle(name, None, tell=self.told.still_running)
        if isinstance(failure, Exception):
            msg = f"{failure}; then removing the machine {name} failed too"
            raise EngineError(msg) from failure

    def end(self, resource_id: str) -> Decimal | None:
        """End the machine, trying twice, and tell its cost from TrajRL's billing, or that it still runs."""
        try:
            try:
                cost = super().end(resource_id)
            except Exception:  # noqa: BLE001 - a machine left running costs money, so ask once more
                cost = super().end(resource_id)
        except BaseException:
            self._settle(resource_id, None, tell=self.told.still_running)
            raise
        self.told.returned(resource_id)
        if cost is None:
            cost = self.machine_cost(resource_id)
        self._settle(resource_id, cost, tell=self.told)
        return cost

    def _settle(
        self, machine: str, cost: Decimal | None, *, tell: Callable[[str, Decimal | None], None]
    ) -> None:
        """Settle the held cost and tell it."""
        held, self._held = self._held, None
        try:
            if held is not None:
                self.guard.settle(held, cost)
        finally:
            tell(machine, cost)


def _cost_words(cost: Decimal | None) -> str:
    """A cost in words; ``None`` is unknown, never zero."""
    return "cost unknown" if cost is None else f"cost {cost} USD"


@dataclass(frozen=True)
class CostTeller:
    """Write a machine's ending and cost in the trace and on the delivered issue."""

    external_id: str
    trace: Callable[[dict[str, object]], None]
    comment: Callable[[str, str], None]

    def __call__(self, machine: str, cost: Decimal | None) -> None:
        """Tell what ``machine`` cost; ``None`` is unknown, never zero."""
        said = _cost_words(cost)
        self._tell(
            "sandbox.ended",
            machine,
            said,
            f"The delivery's TrajRL machine {machine} was told to end: {said}.",
        )

    def rented(self, machine: str) -> None:
        """Write that ``machine`` runs now, so the places view and the next loop can find it."""
        self.trace(rented_rows.rented_row(NAME, machine, self.external_id))

    def returned(self, machine: str) -> None:
        """Write that ``machine`` is gone."""
        self.trace(rented_rows.returned_row(NAME, machine, "its delivery ended"))

    def still_running(self, machine: str, cost: Decimal | None) -> None:
        """Tell that ``machine`` could not be removed, and the command a person can remove it with."""
        said = _cost_words(cost)
        body = (
            f"The delivery's TrajRL machine {machine} could not be removed. It is still running and still "
            f"costs money: {said}. Remove it with `trajrl {' '.join(removal(machine))}`."
        )
        self._tell("sandbox.still_running", machine, said, body)

    def _tell(self, kind: str, machine: str, said: str, body: str) -> None:
        """Write one row in the trace and one comment on the issue."""
        row: dict[str, object] = {"task": f"t-{self.external_id}", "room": machine, "cost": said}
        self.trace({"kind": kind, **row})
        try:
            self.comment(self.external_id, body)
        except Exception as error:  # noqa: BLE001 - the delivery's own outcome outlives a failed comment
            self.trace({"kind": "sandbox.cost_comment_failed", **row, "why": type(error).__name__})


@contextlib.contextmanager
def stopped_by_signal() -> Iterator[None]:
    """Turn a stop signal into an ordinary end, so the machine is ended on the way out.

    Python ends at once on these two signals, and a rented machine would run
    on and cost money. Only the main thread may set a signal's handler.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def stop(signum: int, _frame: object) -> None:
        raise SystemExit(128 + signum)

    before = {signum: signal.signal(signum, stop) for signum in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for signum, handler in before.items():
            signal.signal(signum, handler)


def lease_seconds(engine_s: int) -> int:
    """How long a machine is rented for an engine that may work ``engine_s`` seconds."""
    return engine_s + SETUP_S + GIT_S + SPARE_S


def guard_for(journal: object, cap: Decimal) -> SpendGuard:
    """The spending guard over ``journal``, reading the settings' own cap."""
    return SpendGuard(journal, environ={GO_SWITCH: os.environ.get(GO_SWITCH, ""), CAP_SETTING: str(cap)})


def in_settings_words(error: SpendRefused) -> str:
    """The guard's refusal, naming the cap where the owner sets it."""
    return error.reason.replace(CAP_SETTING, "[trajrl] usd_per_day")


def build_engine(
    place: Place,
    *,
    journal: object,
    run_key: str,
    engine_s: int,
    told: CostTeller,
) -> SandboxEngine:
    """The sandbox engine on TrajRL, its first machine held against the cap or refused."""
    lease_s = lease_seconds(engine_s)
    sandbox = PaidSandbox(
        TrajrlRun(program=place.program, passphrase_file=place.passphrase_file),
        guard=guard_for(journal, place.cap),
        size=place.size,
        told=told,
    )
    try:
        sandbox.hold(key=run_key, lifetime_s=lease_s)
    except SpendRefused as error:
        raise PlaceRefused(in_settings_words(error)) from error
    except ProgramRefused as error:
        raise PlaceRefused(str(error)) from error
    provider = place.model.partition("/")[0]
    engine = SandboxEngine(
        sandbox=sandbox,
        spec=SandboxSpec(
            image="default", size=place.size, network="allow_all", lifetime_s=lease_s, cap_usd=place.cap
        ),
        command=("bash", room.ROOM_FILE, place.model, provider, place.upstream, str(engine_s)),
        times=SandboxTimes(lease_s=lease_s, engine_s=engine_s + SETUP_S, checks_s=0, git_s=GIT_S),
        trace=told.trace,
    )
    engine.files = RoomFiles(
        sent={room.KEY_FILE: place.key_file},
        written={room.PROXY_FILE: room.PROXY_SCRIPT, room.ROOM_FILE: room.ROOM_SCRIPT},
        mandate=room.MANDATE_FILE,
        report=room.REPORT_FILE,
    )
    return engine


__all__ = [
    "CostTeller",
    "PaidSandbox",
    "Place",
    "PlaceRefused",
    "build_engine",
    "open_place",
    "stopped_by_signal",
]
