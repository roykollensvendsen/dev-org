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
from typing import TYPE_CHECKING

from dev_org.agents import sandbox_room as room
from dev_org.agents.protocol import EngineError
from dev_org.agents.sandbox_engine import RoomFiles, SandboxEngine, SandboxTimes
from dev_org.agents.trajrl_adapter import TrajrlAdapter, TrajrlRun, _machine_name, removal
from dev_org.providers.sandbox_io import SandboxSpec
from dev_org.providers.spend import CAP_SETTING, GO_SWITCH, Reservation, SpendGuard, SpendRefused
from dev_org.providers.trajrl import PINNED_SHA256, PinnedProgram, ProgramRefused, admit
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

NAME = "trajrl"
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
    passphrase_file: Path | None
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


def _program(table: Mapping[str, object]) -> PinnedProgram:
    """Dev-org's pinned ``trajrl`` copy with its sign-in and policies, admitted or refused."""
    path = Path(str(table.get("program") or "~/.local/bin/trajrl")).expanduser()
    expires = table.get("sign_in_expires_at")
    if not isinstance(expires, datetime) or expires.tzinfo is None:
        msg = "set sign_in_expires_at under [trajrl] to the sign-in's last date and time, with its zone"
        raise PlaceRefused(msg)
    policies = table.get("launch_policies")
    names = tuple(map(str, policies)) if isinstance(policies, list) else ()
    try:
        program = PinnedProgram(
            path=path, sha256=ACCEPTED_SHA256, sign_in_expires_at=expires, launch_policies=names
        )
        admit(program, now=datetime.now().astimezone())
    except (ProgramRefused, ValueError) as error:
        raise PlaceRefused(str(error)) from error
    return program


def _private_file(path: Path, what: str) -> Path:
    """The file holding a secret, refused when missing or readable by others."""
    if not path.is_file() or path.stat().st_mode & 0o077:
        msg = f"the {what} must be in {path}, readable by its owner only (mode 600)"
        raise PlaceRefused(msg)
    return path


def _passphrase_file(table: Mapping[str, object]) -> Path | None:
    """The file with the disk key's passphrase, when ``passphrase_file`` names one."""
    named = table.get("passphrase_file")
    return _private_file(Path(str(named)).expanduser(), "disk key's passphrase") if named else None


def open_place(table: Mapping[str, object], *, engine: str, model: str) -> Place:
    """Everything a run on TrajRL needs, or ``PlaceRefused`` before anything has started."""
    if engine != "opencode":
        msg = f"only the opencode engine runs on trajrl, not {engine}"
        raise PlaceRefused(msg)
    if os.environ.get(GO_SWITCH, "") != "on":
        msg = f"a run on trajrl costs money and stays off until {GO_SWITCH}=on is set"
        raise PlaceRefused(msg)
    cap = _cap(table)
    size = str(table.get("size") or "large")
    if size not in SIZES:
        msg = f"unknown trajrl size {size!r}; expected one of {', '.join(SIZES)}"
        raise PlaceRefused(msg)
    upstream = str(table.get("model_url") or MODEL_HOSTS.get(model.partition("/")[0], ""))
    if not upstream:
        msg = f"no address is known for the model {model!r}: set model_url under [trajrl]"
        raise PlaceRefused(msg)
    return Place(
        cap=cap,
        size=size,
        key_file=_private_file(forms.sandbox_key_path(), "model key"),
        passphrase_file=_passphrase_file(table),
        program=_program(table),
        model=model,
        upstream=upstream,
    )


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

    def hold(self, *, key: str, lifetime_s: int) -> None:
        """Reserve the next machine's worst cost at the price TrajRL names now, unless already held."""
        if self._held is None:
            rate = self.hourly_price(self.size)
            if rate is None:
                msg = f"TrajRL names no hourly price for a {self.size} machine, so none is rented"
                raise SpendRefused(msg)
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
            self._settle("that failed to start", None, tell=self.told)
            return
        self._settle(name, None, tell=self.told.still_running)
        if isinstance(failure, Exception):
            msg = f"{failure}; then removing the machine {name} failed too"
            raise EngineError(msg) from failure

    def end(self, resource_id: str) -> Decimal | None:
        """End the machine, trying twice, and tell its cost, or that it still runs."""
        try:
            try:
                cost = super().end(resource_id)
            except Exception:  # noqa: BLE001 - a machine left running costs money, so ask once more
                cost = super().end(resource_id)
        except BaseException:
            self._settle(resource_id, None, tell=self.told.still_running)
            raise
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


def build_engine(
    place: Place,
    *,
    journal: object,
    run_key: str,
    engine_s: int,
    told: CostTeller,
) -> SandboxEngine:
    """The sandbox engine on TrajRL, its first machine held against the cap or refused."""
    room_s = engine_s + SETUP_S
    lease_s = room_s + GIT_S + SPARE_S
    # The guard reads its switch and cap from a mapping: the cap here is the settings' own.
    environ = {GO_SWITCH: os.environ.get(GO_SWITCH, ""), CAP_SETTING: str(place.cap)}
    sandbox = PaidSandbox(
        TrajrlRun(program=place.program, passphrase_file=place.passphrase_file),
        guard=SpendGuard(journal, environ=environ),
        size=place.size,
        told=told,
    )
    try:
        sandbox.hold(key=run_key, lifetime_s=lease_s)
    except SpendRefused as error:
        raise PlaceRefused(error.reason.replace(CAP_SETTING, "[trajrl] usd_per_day")) from error
    except ProgramRefused as error:
        raise PlaceRefused(str(error)) from error
    provider = place.model.partition("/")[0]
    engine = SandboxEngine(
        sandbox=sandbox,
        spec=SandboxSpec(
            image="default", size=place.size, network="allow_all", lifetime_s=lease_s, cap_usd=place.cap
        ),
        command=("bash", room.ROOM_FILE, place.model, provider, place.upstream, str(engine_s)),
        times=SandboxTimes(lease_s=lease_s, engine_s=room_s, checks_s=0, git_s=GIT_S),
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
