"""The core's front door to machines: this one, other ones, and rented rooms (issue #3502).

A command may not import the machines layer, the runtime and the providers
(epic #3322). It asks for what it needs through the contracts here:
``LoopMachine``, ``RentedRooms``, ``Machine`` with ``Lanes`` for the other
machines the loop fills (issue #3532), and ``RemoteMachine`` for one reached by
SSH (issue #3573). The core knows only what they offer; the caller hands in the
adapter that fulfils them (ADR-DEV-012), which ``dev_org.machines_choice``
picks. The plain values of a rented job live here too, in the core's common
part, so the providers read them without importing upward.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence, Sized
    from decimal import Decimal
    from pathlib import Path

    from dev_org.core.places import Limits, Places

#: The switch that allows a paid run: only the exact value ``on`` switches it on.
GO_SWITCH = "DEVORG_PAID_RUNS"


class SpendRefused(Exception):  # noqa: N818 - named for what it says
    """A paid run may not start; ``reason`` says why in plain words."""

    def __init__(self, reason: str) -> None:
        """Keep the reason as the message."""
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class JobRequest:
    """One keyless job: what runs, at which commit, where, and for how long.

    ``backend`` and ``rate_usd_per_hour`` name the provider and what its room
    costs, so the spend guard can reserve before a room is made. ``key`` is
    the idempotency key the room is created under. ``results_dir=None`` makes
    a fresh directory once a room has run.
    """

    backend: str
    rate_usd_per_hour: Decimal | None
    repo: Path
    commit: str
    argv: Sequence[str]
    results: Sequence[str]
    results_dir: Path | None
    key: str
    image: str
    size: str
    lifetime_s: int
    timeout_s: int


@dataclass(frozen=True)
class JobResult:
    """How one job in a rented room ended, and what it brought home.

    ``stage`` is ``clone`` when the bundle could not be unpacked in the room
    (the command never ran) and ``run`` otherwise. ``results`` maps each
    result file that came back to the SHA-256 of what arrived; a file the
    room did not produce is listed in ``missing``. ``results_dir`` is where
    they were written, or ``None`` when nothing was fetched into a directory
    the run would have made itself. ``cost_usd`` is ``None`` when the
    provider cannot say, which is never zero.
    """

    resource_id: str
    stage: str
    exit_code: int
    timed_out: bool
    output_tail: str
    results: dict[str, str]
    missing: tuple[str, ...]
    results_dir: Path | None
    reserved_usd: Decimal
    cost_usd: Decimal | None


class InFlight(Protocol):
    """Counts the deliveries running now, by wrapping the loop's deliver call."""

    def count(self) -> int:
        """How many wrapped deliveries run now."""
        ...

    def wrap[T, R](self, deliver: Callable[[T], R]) -> Callable[[T], R]:
        """``deliver`` counted as in flight from its start to its end."""
        ...


class LoopMachine(Protocol):
    """What the loop asks of the machine it runs on."""

    def in_flight(self) -> InFlight:
        """A fresh counter with nothing in flight."""
        ...

    def places(
        self,
        work_folder: Path,
        limits: Limits | None = None,
        in_flight: Callable[[], int] = ...,
        draining: Callable[[], Sized] = ...,
    ) -> Callable[[], Places]:
        """A hook that counts the deliveries the machine holds now.

        The room of those ``in_flight`` and of a ``draining`` loop's is added back.
        """
        ...

    def disk_low(self, work_folder: Path) -> Callable[[], dict[str, object] | None]:
        """A hook that names the work or temporary folder whose disk is too full, or None."""
        ...


class RentedRooms(Protocol):
    """What a command asks for to run one job in a rented room."""

    def resolve_commit(self, repo: Path, ref: str) -> str:
        """The full commit id ``ref`` names in ``repo``, or raise ``ValueError``."""
        ...

    def new_key(self, commit: str, nonce: str) -> str:
        """The idempotency key a room for this commit is created under."""
        ...

    def run_job(self, request: JobRequest, *, sandbox: object, journal: object) -> JobResult:
        """Run the job in one room of ``sandbox``, its cost held against the cap in ``journal``.

        ``sandbox`` is the provider's own adapter, which the core only hands
        on. Raises ``SpendRefused`` before any room is made when the cap says no.
        """
        ...


class Machine(Protocol):
    """One other machine the settings name: how many deliveries it runs at once."""

    @property
    def lanes(self) -> int:
        """The deliveries this machine may run at the same time."""
        ...


class Lanes[I](Protocol):
    """A ``deliver`` for the loop that spreads deliveries over several machines."""

    @property
    def lanes(self) -> int:
        """Every lane the loop may run at once: its own and the machines'."""
        ...

    def __call__(self, chosen: I, /) -> object:
        """Run one delivery on a free lane."""
        ...


class BuildLanes[M: Machine, I](Protocol):
    """Makes the lanes over this machine's ``deliver`` and the other machines; the choice picks which."""

    def __call__(
        self,
        *,
        local: Callable[[I], object],
        local_lanes: int,
        nodes: Sequence[M],
        on_event: Callable[[str, dict[str, object]], None],
    ) -> Lanes[I]:
        """The lanes, filling this machine's own first."""
        ...


class RemoteRan(Protocol):
    """What one command on another machine returned."""

    @property
    def code(self) -> int:
        """The exit code; 0 when it went well."""
        ...

    @property
    def out(self) -> str:
        """What the command printed."""
        ...


class RemoteMachine(Protocol):
    """What ``dev-org deploy`` asks of the machine it sets a hub up on (issue #3573)."""

    @property
    def host(self) -> str:
        """The name the machine is reached by."""
        ...

    def script(self, text: str) -> RemoteRan:
        """Run ``text`` as a shell script there, stopping at its first failure."""
        ...

    def copy(self, local: Path, remote: str) -> RemoteRan:
        """Copy one local file to ``remote``, a path below the home folder there, for its owner only."""
        ...
