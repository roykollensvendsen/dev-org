"""A narrow contract for a rented sandbox, and an in-memory stand-in for it.

Implements issue #344.

``ExecutionBackend`` in ``providers/contracts.py`` covers creating, running
on and ending an environment. A rented, sealed-off machine needs four things
it does not have: moving a file in, moving a file out, changing the network
of a machine that is already running, and listing what is still alive so
that nothing is left running and billed. ``SandboxIO`` is that contract. It
sits beside ``ExecutionBackend``, which the issue says stays untouched.

The shape follows what was measured by hand against one such service on
2026-12-03 (issue #341), not what its documentation promised:

- A create can fail at the front end with no room made, and resending the
  same idempotency key then works. So ``create`` takes the key, and the same
  key never makes a second room.
- The network of a running room can be switched between "deny everything"
  and "allow these hosts", so ``set_network`` takes a mode and a host list.
- A file came back with a matching SHA-256, so ``get`` returns the digest of
  what it received and the caller compares it with what it expected.
- The cost of a room is read from a usage figure after the room is gone,
  and that figure carries an "estimated" flag. So ``end`` returns ``None``
  for "not known". ``None`` is never zero: a caller that adds costs up must
  treat it as "could be anything up to the cap".
- On the one account tried, the documented limit on live rooms did not
  apply, so a caller cannot lean on the service to stop a leak. ``live``
  lists rooms by the prefix of the key they were created under, which is
  the one name the caller chose.

One rule runs through all of it: an operation a backend cannot do raises
``UnsupportedOperation`` and shows as ``False`` in ``describe``. It is never
imitated with something weaker.

``FakeSandbox`` is the stand-in. It keeps rooms, files and network settings
in memory so later code can be tested without renting anything.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.adapters.machines.providers.contracts import CapabilityReport

if TYPE_CHECKING:
    from decimal import Decimal

#: The operations a backend reports on, one name each. ``cost`` is the
#: ability to say what a room cost once it has ended.
CAPABILITIES = frozenset({"exec", "put", "get", "set_network", "live", "cost"})

#: Network modes of a room. ``allowlist`` lets through the named hosts only.
#: ``deny_all`` and ``allowlist`` are the two modes measured in the trial;
#: ``allow_all`` is this module's own name for an open network, not measured,
#: and an adapter has to map it to whatever its service calls that.
NETWORK_MODES = frozenset({"allow_all", "deny_all", "allowlist"})

_COMMAND_NOT_FOUND = 127  # what a shell answers for a command it does not have
_TIMED_OUT = 124  # what timeout(1) answers when the time limit is reached


class SandboxError(Exception):
    """Something a sandbox backend refuses or cannot do."""


class UnsupportedOperation(SandboxError):  # noqa: N818 - named for what it says
    """The backend cannot do this, and does not pretend to.

    ``capability`` is the name that reads ``False`` in ``describe``.
    """

    def __init__(self, *, provider: str, capability: str) -> None:
        """Name the provider and the capability it lacks."""
        super().__init__(f"{provider} cannot do {capability}")
        self.provider = provider
        self.capability = capability


class SandboxNotLive(SandboxError):  # noqa: N818 - named for what it says
    """The room was never made, or has ended."""


def _check_network(network: str, allow: Sequence[str]) -> None:
    """Refuse a network setting that no backend could honour."""
    if network not in NETWORK_MODES:
        msg = f"unknown network mode {network!r}; expected one of {sorted(NETWORK_MODES)}"
        raise ValueError(msg)
    if (network == "allowlist") != bool(allow):
        msg = "an allowlist network needs hosts, and only an allowlist network takes them"
        raise ValueError(msg)


@dataclass(frozen=True)
class SandboxSpec:
    """What one rented room must be, in terms no single provider owns.

    ``lifetime_s`` is when the provider ends the room by itself, and
    ``cap_usd`` is the most this room may cost; both are the caller's
    backstop against a room that is forgotten. ``labels`` are name and value
    pairs the provider stores with the room, which is how cost is read back
    per job. ``required`` names capabilities the room must have: a backend
    that lacks one refuses the create instead of making a weaker room.
    """

    image: str
    size: str
    network: str
    lifetime_s: int
    cap_usd: Decimal
    egress_allowlist: tuple[str, ...] = ()
    labels: tuple[tuple[str, str], ...] = ()
    required: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        """Refuse a spec that could only ever fail at the provider."""
        _check_network(self.network, self.egress_allowlist)
        if self.lifetime_s <= 0:
            msg = f"lifetime must be a positive number of seconds, not {self.lifetime_s}"
            raise ValueError(msg)
        if self.cap_usd <= 0:
            msg = f"cost cap must be a positive dollar amount, not {self.cap_usd}"
            raise ValueError(msg)


@dataclass(frozen=True)
class ExecResult:
    """How one command ended.

    ``timed_out`` means the time limit stopped it, in which case
    ``exit_code`` is not the command's own. ``output_tail`` is the end of
    what it printed, not all of it.
    """

    exit_code: int
    timed_out: bool
    output_tail: str


@runtime_checkable
class SandboxIO(Protocol):
    """Make a rented room, work in it, move files, close its network, end it."""

    def create(self, *, spec: SandboxSpec, idempotency_key: str) -> str:
        """Make a room and return its id; the same key returns the same room.

        Raises ``UnsupportedOperation`` and makes nothing when ``spec.required``
        names a capability this backend lacks.
        """
        ...

    def describe(self, resource_id: str) -> CapabilityReport:
        """Report which operations work here, and whether the room is running."""
        ...

    def exec(
        self,
        *,
        resource_id: str,
        argv: Sequence[str],
        timeout_s: int,
        cwd: str = "",
        stdin: bytes = b"",
    ) -> ExecResult:
        """Run one command to its end or to the time limit."""
        ...

    def put(self, *, resource_id: str, local: Path, remote: str) -> None:
        """Copy a local file into the room."""
        ...

    def get(self, *, resource_id: str, remote: str, local: Path) -> str:
        """Copy a file out of the room; return the SHA-256 of what arrived."""
        ...

    def set_network(self, *, resource_id: str, network: str, allow: Sequence[str]) -> None:
        """Change the network of a running room to ``network``.

        ``allow`` is the host list for ``allowlist`` and empty otherwise.
        """
        ...

    def end(self, resource_id: str) -> Decimal | None:
        """End the room; safe to repeat.

        Returns what it cost in dollars, or ``None`` when that is not known.
        ``None`` is never to be read as zero.
        """
        ...

    def live(self, *, prefix: str) -> list[str]:
        """Ids of running rooms whose idempotency key starts with ``prefix``."""
        ...


#: A test's own command handler: the room's files, the command, its input.
FakeRun = Callable[[dict[str, bytes], Sequence[str], bytes], ExecResult]


@dataclass
class _Room:
    key: str
    spec: SandboxSpec
    network: str
    allow: tuple[str, ...]
    files: dict[str, bytes]
    commands: list[tuple[tuple[str, ...], str]]
    running: bool = True


class FakeSandbox:
    """An in-memory ``SandboxIO`` for tests; it rents nothing.

    ``without`` names operations this instance cannot do, so a test can see
    how its code meets a weaker backend. ``cost_usd`` is what every room
    costs when it ends; left out, the cost is unknown. ``run`` handles any
    command other than the four built in (``true``, ``false``, ``sleep``,
    ``cat``) and may change the room's files; without it such a command
    answers as a shell does for one it does not have.
    """

    provider_name = "fake"

    def __init__(
        self,
        *,
        without: Iterable[str] = (),
        cost_usd: Decimal | None = None,
        run: FakeRun | None = None,
    ) -> None:
        """Start with no rooms."""
        lacking = frozenset(without)
        if unknown := lacking - CAPABILITIES:
            msg = f"not a sandbox capability: {sorted(unknown)}"
            raise ValueError(msg)
        if cost_usd is None:
            lacking |= {"cost"}
        self._offered = CAPABILITIES - lacking
        self._cost_usd = cost_usd
        self._run = run
        self._rooms: dict[str, _Room] = {}
        self._by_key: dict[str, str] = {}

    # -- the contract ---------------------------------------------------------
    def create(self, *, spec: SandboxSpec, idempotency_key: str) -> str:
        """Make a room, or return the one this key already made.

        Two answers here are the stand-in's own choice, not measured service
        behaviour: a key whose room has ended still returns that ended room,
        and a key resent with a different spec returns the first room as it
        was made.
        """
        if idempotency_key in self._by_key:
            return self._by_key[idempotency_key]
        for name in sorted(spec.required - self._offered):
            raise UnsupportedOperation(provider=self.provider_name, capability=name)
        resource_id = f"{self.provider_name}-{len(self._rooms) + 1}"
        self._rooms[resource_id] = _Room(
            key=idempotency_key,
            spec=spec,
            network=spec.network,
            allow=spec.egress_allowlist,
            files={},
            commands=[],
        )
        self._by_key[idempotency_key] = resource_id
        return resource_id

    def describe(self, resource_id: str) -> CapabilityReport:
        """Report what this instance offers and whether the room is running."""
        room = self._room(resource_id, running=False)
        capabilities = {name: name in self._offered for name in sorted(CAPABILITIES)}
        return CapabilityReport(
            provider=self.provider_name,
            capabilities=capabilities,
            missing=[name for name, offered in capabilities.items() if not offered],
            cost="unknown" if self._cost_usd is None else f"{self._cost_usd} USD",
            lifecycle_status="running" if room.running else "ended",
            region="memory",
            isolation="none",
        )

    def exec(
        self,
        *,
        resource_id: str,
        argv: Sequence[str],
        timeout_s: int,
        cwd: str = "",
        stdin: bytes = b"",
    ) -> ExecResult:
        """Answer the built-in commands; hand any other to the test's handler."""
        self._need("exec")
        room = self._room(resource_id)
        room.commands.append((tuple(argv), cwd))
        match list(argv):
            case ["true"]:
                return ExecResult(exit_code=0, timed_out=False, output_tail="")
            case ["false"]:
                return ExecResult(exit_code=1, timed_out=False, output_tail="")
            case ["sleep", seconds]:
                late = float(seconds) > timeout_s
                return ExecResult(exit_code=_TIMED_OUT if late else 0, timed_out=late, output_tail="")
            case ["cat"]:
                return ExecResult(exit_code=0, timed_out=False, output_tail=stdin.decode(errors="replace"))
        if self._run is not None:
            return self._run(room.files, argv, stdin)
        return ExecResult(
            exit_code=_COMMAND_NOT_FOUND,
            timed_out=False,
            output_tail=f"{argv[0] if argv else ''}: command not found",
        )

    def put(self, *, resource_id: str, local: Path, remote: str) -> None:
        """Copy a local file into the room's files."""
        self._need("put")
        self._room(resource_id).files[remote] = Path(local).read_bytes()

    def get(self, *, resource_id: str, remote: str, local: Path) -> str:
        """Write one of the room's files locally and return its SHA-256."""
        self._need("get")
        files = self._room(resource_id).files
        if remote not in files:
            msg = f"no file {remote} in {resource_id}"
            raise FileNotFoundError(msg)
        Path(local).write_bytes(files[remote])
        return hashlib.sha256(files[remote]).hexdigest()

    def set_network(self, *, resource_id: str, network: str, allow: Sequence[str]) -> None:
        """Change the room's recorded network setting."""
        self._need("set_network")
        room = self._room(resource_id)
        _check_network(network, allow)
        room.network, room.allow = network, tuple(allow)

    def end(self, resource_id: str) -> Decimal | None:
        """End the room and return its cost, or ``None`` when that is unknown."""
        room = self._rooms.get(resource_id)
        if room is None:
            return None
        room.running = False
        return self._cost_usd if "cost" in self._offered else None

    def live(self, *, prefix: str) -> list[str]:
        """Ids of running rooms whose key starts with ``prefix``, oldest first."""
        self._need("live")
        return [
            resource_id
            for resource_id, room in self._rooms.items()
            if room.running and room.key.startswith(prefix)
        ]

    # -- for the test to look inside ------------------------------------------
    def network(self, resource_id: str) -> tuple[str, tuple[str, ...]]:
        """The room's network mode and allowed hosts, as last set."""
        room = self._room(resource_id, running=False)
        return room.network, room.allow

    def files(self, resource_id: str) -> dict[str, bytes]:
        """The room's files by remote path."""
        return self._room(resource_id, running=False).files

    def commands(self, resource_id: str) -> list[tuple[tuple[str, ...], str]]:
        """Every command the room was asked to run, with its directory."""
        return self._room(resource_id, running=False).commands

    # -- helpers --------------------------------------------------------------
    def _need(self, capability: str) -> None:
        if capability not in self._offered:
            raise UnsupportedOperation(provider=self.provider_name, capability=capability)

    def _room(self, resource_id: str, *, running: bool = True) -> _Room:
        room = self._rooms.get(resource_id)
        if room is None or (running and not room.running):
            msg = f"{resource_id} is not a running room"
            raise SandboxNotLive(msg)
        return room


__all__ = [
    "CAPABILITIES",
    "NETWORK_MODES",
    "ExecResult",
    "FakeRun",
    "FakeSandbox",
    "SandboxError",
    "SandboxIO",
    "SandboxNotLive",
    "SandboxSpec",
    "UnsupportedOperation",
]
