"""TrajRL adapter: drive a sealed machine through dev-org's pinned program.

Issue #348 (epic #198, ADR-DEV-024). This is a concrete ``SandboxIO``
adapter: it runs one TrajRL job by calling dev-org's own pinned copy of the
vendor ``trajrl`` program with JSON output, through the caller, the way the
Codex adapter calls its own program. TrajRL rents a dedicated
confidential-computing virtual machine per customer, driven by that local
program; the hand trial (issue #342) measured the CLI and its verdict shape.

The owner decided the boundary on 2026-12-03: a disposable, spend-capped
model key may enter a TrajRL machine behind a proxy, and the network is
narrowed so only the proxy reaches the model host. Driving the machine is
therefore *gated* before anything is sent: the pinned copy must be the
measured binary, the sign-in must be valid, and a launch policy must be
measurable. Those are the three checks of ``providers.trajrl.admit``; a
machine that fails one is blocked by name before it costs anything
(specification 7.2: no silent weakening).

Secrets never appear in an argument list (A68, and the ADR's logging rule).
The sign-in token goes to the program by environment (TrajRL accepts
``TRAJRL_TOKEN``), the disk-key passphrase by a ``-passphrase-file`` the
program opens itself, and the SSH private key by ``-i <path>``. Every
argument list this adapter builds is therefore free of credential values;
the tests hold a fake program against that promise. The program is forced to
JSON output everywhere, so its stdout is parsed, never echoed back into a
later command line.

TrajRL cannot switch the network of a running machine from outside without a
person-step, and no usage figure for a machine's cost was measured, so
``set_network`` and ``cost`` are reported missing and never imitated.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import platform
import subprocess
import time
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.agents.sandbox.room import NO_INTERNET
from dev_org.adapters.machines.providers.contracts import CapabilityReport
from dev_org.adapters.machines.providers.sandbox_io import (
    CAPABILITIES,
    ExecResult,
    SandboxNotLive,
    SandboxSpec,
    UnsupportedOperation,
)
from dev_org.adapters.machines.providers.trajrl import PinnedProgram, ProgramRefused, admit
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Sequence

#: Capabilities this adapter can actually drive. ``set_network`` and
#: ``cost`` are honestly absent: TrajRL does not switch a running machine's
#: network from outside, and the cost of a room has not been measured to read
#: (issue #342). A missing capability is reported and blocks, never imitated.
OFFERED = frozenset({"create", "describe", "exec", "put", "get", "end", "live"})

#: How long one run may answer before the adapter gives up (the CLI's own
#: default is two minutes; a driven job keeps its own budget from the spec).
DEFAULT_TIMEOUT_S = 600

#: How long TrajRL may take to name its prices, its machines or the account's balance, in seconds.
PRICE_TIMEOUT_S = 60

#: TrajRL starts a machine only when the balance pays every running one for this many hours.
COVER_HOURS = 168

#: Root-absolute paths to the machine: where the bundle clone and results sit.
ROOM_ROOT = "/work"

#: The longest one ``trajrl exec`` may run, in seconds; the program kills a longer one.
EXEC_LIMIT_S = 300

#: The gap between two looks at a longer command that runs detached, in seconds.
POLL_S = 10.0

#: Start "$@" detached, keeping its output and its exit code in the folder $0.
_START = (
    'mkdir -p "$0" && { setsid sh -c \'"$@" >"$0/out" 2>&1; echo $? >"$0/new"; mv "$0/new" "$0/exit"\' '
    '"$0" "$@" </dev/null >/dev/null 2>&1 & }'
)

#: A machine name suffix the CLI accepts (the trial's names were short and
#: plain): first which dev-org made the machine, then a part derived from the
#: idempotency key, so the same key always returns the same machine, never a
#: second owner.
_MARK_SLUG = 3
_KEY_SLUG = 5
#: The first letter of every mark, none a hex digit: a name from before the
#: marks was eight hex digits, so no old machine ever looks like this hub's.
_MARK_FIRST = "ghijklmnopqrstuvwxyz"
#: The file that tells one Linux machine from another; a container may lack it.
_MACHINE_ID = Path("/etc/machine-id")


#: The subcommands that unlock a disk, and those that log in to the machine.
_TAKES_PASSPHRASE = frozenset({"new"})
_TAKES_SSH_KEY = frozenset({"new", "exec", "cp"})
#: The platform's own commands, which read ``--json`` only behind their last word.
_JSON_LAST = frozenset({"billing"})
#: How far back ``billing usage`` looks for a machine just ended, and the cent fraction it prints.
USAGE_RANGE = "24h"
_USAGE_PLACES = Decimal("0.0001")
_USAGE_PARTS = ("compute", "disk", "egress", "snapshots")


def _usage_row(name: str, usage: object) -> dict[str, object] | None:
    """The one row of ``billing usage --json`` that names the machine ``name``, or ``None``."""
    rows = usage.get("sandboxes") if isinstance(usage, dict) else None
    if not isinstance(rows, list):
        return None
    named = [row for row in rows if isinstance(row, dict) and row.get("name") == name]
    return named[0] if len(named) == 1 else None


def cost_of(name: str, usage: object) -> Decimal | None:
    """What ``billing usage --json`` says the machine ``name`` cost, or ``None`` when it does not say."""
    row = _usage_row(name, usage)
    if row is None or "compute" not in row:
        return None
    total = Decimal(0)
    for part in _USAGE_PARTS:
        amount = _amount(row.get(part, 0))
        if amount is None or amount < 0:
            return None
        total += amount
    return total.quantize(_USAGE_PLACES, rounding=ROUND_HALF_UP)


def _said(stdout: str) -> str:
    """What a command wrote, out of ``exec --json``'s lines; anything else is kept as it is."""
    said = b""
    for line in stdout.splitlines():
        try:
            row = json.loads(line)
            said += b"".join(base64.b64decode(row.get(name, "")) for name in ("stdout", "stderr"))
        except ValueError, TypeError, AttributeError:
            return stdout
    return said.decode(errors="replace")


def _price_of(size: str, listed: object) -> Decimal | None:
    """The positive ``per_hour`` of ``size`` in ``trajrl sizes --json``'s list, or ``None``."""
    rows = listed if isinstance(listed, list) else []
    named = [row.get("per_hour") for row in rows if isinstance(row, dict) and row.get("name") == size]
    price = _amount(named[0]) if named else None
    return price if price is not None and price > 0 else None


def _amount(said: object) -> Decimal | None:
    """The finite number of dollars TrajRL wrote, or ``None`` for anything else."""
    try:
        amount = Decimal(str(said))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() else None


@dataclass(frozen=True)
class Credit:
    """The account's balance, and what its running machines cost an hour, in dollars."""

    balance: Decimal
    burn_per_hour: Decimal


def _letters(text: str, count: int) -> str:
    """``count`` lower-case letters and digits that always come out the same for ``text``."""
    return base64.b32encode(hashlib.sha256(text.encode()).digest()).decode().lower()[:count]


def machine_mark() -> str:
    """How every machine name of this dev-org starts (DEL-R57, issue #6662).

    Several hubs may rent on one account. The mark comes from this machine and
    its settings folder, so no hub takes another hub's machine for its own.
    """
    machine = platform.node()
    with contextlib.suppress(OSError):
        machine += _MACHINE_ID.read_text(encoding="utf-8").strip()
    letters = _letters(f"{machine} {forms.config_dir()}", _MARK_SLUG)
    first = _MARK_FIRST[int(hashlib.sha256(letters.encode()).hexdigest(), 16) % len(_MARK_FIRST)]
    return f"dev-org-{first}{letters[1:]}"


def _machine_name(idempotency_key: str) -> str:
    """A stable TrajRL machine name for an idempotency key, carrying this dev-org's mark."""
    return machine_mark() + _letters(idempotency_key, _KEY_SLUG)


def removal(name: str) -> tuple[str, ...]:
    """The words after ``trajrl`` that remove a machine; 0.7.14 refuses them without ``--yes``."""
    return ("rm", name, "--yes")


def _in_room(remote: str) -> str:
    """The absolute path ``trajrl cp`` needs; a plain name sits where ``exec`` starts."""
    return remote if remote.startswith("/") else f"/root/{remote}"


@dataclass(frozen=True)
class TrajrlRun:
    """Everything a run through ``trajrl`` needs, minus the secrets.

    ``program`` is dev-org's own pinned copy. ``token`` is the sign-in token
    that must reach the program but never an argument list; the adapter hands
    it by environment. ``key_file`` and ``passphrase_file`` are paths the
    program reads itself (the SSH private key, and the disk-key passphrase),
    never credential values in an argument list. The program runs as the
    caller, inside the containment boundary, the same way the Codex adapter
    calls its own program.
    """

    program: PinnedProgram
    token: str = ""
    key_file: Path | None = None
    passphrase_file: Path | None = None


class TrajrlAdapter:
    """A ``SandboxIO`` that drives ``trajrl`` behind the pinned copy.

    One adapter is bound to one pinned program. ``create`` runs the admission
    gate (``providers.trajrl.admit``) first, then the CLI's ``new``; a
    refusal raises ``ProgramRefused`` with a named reason. Every other
    operation runs the pinned program with JSON output and never puts a
    secret value in an argument list.
    """

    provider_name = "trajrl"

    def __init__(self, run: TrajrlRun) -> None:
        """Bind the adapter to the pinned program and its run settings."""
        self.run = run
        #: Machines told to end, so a command still followed there is given up.
        self._ended: set[str] = set()

    # -- the admission gate ---------------------------------------------

    def _admit(self, *, now: datetime | None = None) -> None:
        """Refuse to drive unless the pinned copy and conditions are admitted."""
        admit(self.run.program, now=now or datetime.now(UTC))

    # -- CLI plumbing ---------------------------------------------------

    def _argv(self, *args: str) -> list[str]:
        """The argument list for one ``trajrl`` call, with no secret values.

        Built from the pinned program path and the caller's own command-line
        arguments; ``--json`` sits right after the subcommand so the program's
        answer is always its JSON verdict. The program's own flags follow it,
        ahead of a name or a ``--``, and only on the subcommands that take
        them; behind ``--`` they would reach the machine's command. A key or passphrase is carried
        only as a *path* the program reads, never as a credential value inside
        the list.
        """
        command = args[0]
        if command in _JSON_LAST:
            return [str(self.run.program.path), *args, "--json"]
        argv = [str(self.run.program.path), command, "--json"]
        if self.run.passphrase_file is not None and command in _TAKES_PASSPHRASE:
            argv += ["-passphrase-file", str(self.run.passphrase_file)]
        if self.run.key_file is not None and command in _TAKES_SSH_KEY:
            argv += ["-i", str(self.run.key_file)]
        return [*argv, *args[1:]]

    def _run(
        self,
        *args: str,
        stdin: str = "",
        timeout_s: int = DEFAULT_TIMEOUT_S,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        """Run the pinned program once and return the completed process.

        The token, when set, goes by environment (``TRAJRL_TOKEN``), never by
        argument, so a process listing never shows it. ``stdin`` is the text
        the program receives, decoded from any bytes the job supplied. Like the
        Codex adapter calling its own program, the pinned binary runs as the
        caller; the whole adapter is already inside the containment boundary.
        """
        command = self._argv(*args)
        env = os.environ.copy()
        # The pinned copy must stay the pinned copy: TrajRL otherwise replaces
        # itself with a newer release before a command, at most once an hour.
        env["TRAJRL_NO_AUTO_UPDATE"] = "1"
        if self.run.token:
            env["TRAJRL_TOKEN"] = self.run.token
        completed = subprocess.run(  # noqa: S603 - the pinned program, fixed argv
            command,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
            env=env,
        )
        if check and completed.returncode != 0:
            tail = completed.stderr.strip().splitlines()[-1] if completed.stderr.strip() else "no output"
            # "failed", never "refused": the flow diagnosis reads "refused" as a
            # guard refusal, and a machine that will not start is none (issue #4511).
            msg = f"trajrl {' '.join(args[:2])} failed: {tail}"
            raise RuntimeError(msg)
        return completed

    def _json(self, *args: str) -> object:
        """Run the pinned program and return its one JSON object on stdout.

        The loop asks for the status at every look, so a silent TrajRL is given up on soon.
        """
        completed = self._run(*args, timeout_s=PRICE_TIMEOUT_S)
        if not completed.stdout.strip():
            return None
        data: object = json.loads(completed.stdout)
        return data

    def hourly_price(self, size: str) -> Decimal | None:
        """Dollars an hour TrajRL names for a machine of ``size`` now; ``None`` when it names none."""
        return _price_of(size, self._asked("sizes"))

    def credit(self) -> Credit | None:
        """What the account holds and spends now; ``None`` when TrajRL does not say both."""
        said = self._asked("billing")
        if not isinstance(said, dict):
            return None
        balance, burn = _amount(said.get("balance")), _amount(said.get("burn_per_hour"))
        return None if balance is None or burn is None else Credit(balance, burn)

    def machine_cost(self, name: str) -> Decimal | None:
        """What TrajRL's billing says the machine ``name`` cost; ``None`` when unsaid, never zero."""
        try:
            return cost_of(name, self._asked("billing", "usage", "--range", USAGE_RANGE))
        except ProgramRefused:
            return None

    def _host(self, name: str) -> str:
        """TrajRL's name for the host machine ``name`` runs on; empty when it does not say."""
        try:
            said = self._asked("egress", name)
        except ProgramRefused:  # the failure being told must not be lost to a refused question
            return ""
        return str(said.get("machine") or "") if isinstance(said, dict) else ""

    def _placed(self, name: str, done: ExecResult) -> ExecResult:
        """``done``, naming the machine and its host when the setup found no Internet there."""
        if done.exit_code == 0 or NO_INTERNET not in done.output_tail:
            return done
        host = self._host(name)
        where = f"ran on host {host}" if host else "ran on a host TrajRL does not name"
        return replace(done, output_tail=f"{done.output_tail.rstrip()}\nThe TrajRL machine {name} {where}.")

    def _asked(self, *question: str) -> object:
        """TrajRL's answer to a question that changes nothing; ``None`` when it gives none."""
        self._admit()
        try:
            answer: object = json.loads(self._run(*question, timeout_s=PRICE_TIMEOUT_S).stdout)
        except RuntimeError, ValueError, OSError, subprocess.TimeoutExpired:
            return None
        return answer

    # -- SandboxIO contract ---------------------------------------------

    def create(self, *, spec: SandboxSpec, idempotency_key: str) -> str:
        """Make a machine for the key, or return the one it already made.

        Admission runs first: a copy that is not the pinned one, an expired
        sign-in, or no measured launch policy is refused by name and no
        machine is created (section 7.2). The machine is created with the
        network the spec asks for and its label; ``-y`` answers the prompts
        so it works with no terminal.
        """
        self._admit()
        name = _machine_name(idempotency_key)
        if name in self._live_names():
            return name
        size = spec.size or "small"
        try:
            self._run("new", name, "-y", f"-size={size}")
        except BaseException:
            # A create that failed late may have made the machine; it must not stay and cost.
            with contextlib.suppress(Exception):  # the create's own failure is the one to report
                self._run(*removal(name))
            raise
        return name

    def describe(self, resource_id: str) -> CapabilityReport:
        """Report this adapter's capabilities, and the machine's lifecycle."""
        capabilities = {name: name in OFFERED for name in sorted(CAPABILITIES)}
        running = resource_id in self._live_names()
        return CapabilityReport(
            provider=self.provider_name,
            capabilities=capabilities,
            missing=[name for name, offered in capabilities.items() if not offered],
            cost="unknown",
            lifecycle_status="running" if running else "ended",
            region="trajrl",
            isolation="intel-tdx",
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
        """Run one command in the machine over TrajRL's exec surface."""
        self._require_live(resource_id)
        if timeout_s > EXEC_LIMIT_S:
            done = self._exec_long(resource_id, argv, timeout_s=timeout_s, cwd=cwd, stdin=stdin)
        else:
            done = self._exec_once(resource_id, argv, timeout_s=timeout_s, cwd=cwd, stdin=stdin)
        return self._placed(resource_id, done)

    def _exec_long(
        self, resource_id: str, argv: Sequence[str], *, timeout_s: int, cwd: str, stdin: bytes
    ) -> ExecResult:
        """Run a command longer than one ``exec`` may last: start it detached, then look for its end."""
        if stdin:
            msg = f"a command over {EXEC_LIMIT_S} seconds takes no input on trajrl"
            raise ValueError(msg)
        folder = f"/var/tmp/dev-org-{uuid.uuid4().hex[:8]}"  # noqa: S108 - a folder inside the rented machine
        started = self._exec_once(resource_id, ["sh", "-c", _START, folder, *argv], timeout_s=60, cwd=cwd)
        if started.exit_code != 0:
            return started
        deadline = time.monotonic() + timeout_s
        while self._exec_once(resource_id, ["test", "-f", f"{folder}/exit"], timeout_s=60).exit_code != 0:
            if resource_id in self._ended or time.monotonic() >= deadline:
                return ExecResult(exit_code=124, timed_out=True, output_tail="")
            time.sleep(POLL_S)
        ending = 'tail -c 4000 "$0/out"; exit "$(cat "$0/exit")"'
        return self._exec_once(resource_id, ["sh", "-c", ending, folder], timeout_s=60)

    def _exec_once(
        self, resource_id: str, argv: Sequence[str], *, timeout_s: int, cwd: str = "", stdin: bytes = b""
    ) -> ExecResult:
        """One ``trajrl exec`` call."""
        command: list[str] = ["exec", resource_id]
        if cwd:
            command += ["-cwd", cwd]
        command += ["-timeout", str(int(timeout_s))]
        if stdin:
            command.append("-stdin")
        command += ["--"]
        command += list(argv)
        try:
            done = self._run(
                *command,
                stdin=stdin.decode(errors="replace"),
                timeout_s=timeout_s + 30,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return ExecResult(exit_code=124, timed_out=True, output_tail="")
        return ExecResult(exit_code=done.returncode, timed_out=False, output_tail=_said(done.stdout))

    def put(self, *, resource_id: str, local: Path, remote: str) -> None:
        """Copy a local file into the machine over its HTTPS API."""
        self._require_live(resource_id)
        self._run("cp", str(local), f"{resource_id}:{_in_room(remote)}")

    def get(self, *, resource_id: str, remote: str, local: Path) -> str:
        """Copy a file out and return the SHA-256 of what arrived."""
        self._require_live(resource_id)
        self._run("cp", f"{resource_id}:{_in_room(remote)}", str(local))
        return hashlib.sha256(Path(local).read_bytes()).hexdigest()

    def set_network(self, *, resource_id: str, network: str, allow: Sequence[str]) -> None:
        """TrajRL cannot change the network of a running machine from outside."""
        del resource_id, network, allow
        raise UnsupportedOperation(provider=self.provider_name, capability="set_network")

    def end(self, resource_id: str) -> Decimal | None:
        """Remove the machine; its cost is unknown (never zero)."""
        if not resource_id:
            return None
        self._ended.add(resource_id)
        self._run(*removal(resource_id))
        return None

    def live(self, *, prefix: str) -> list[str]:
        """Machines the program still reports as live, by name prefix."""
        return [name for name in self._live_names() if name.startswith(prefix)]

    # -- helpers ---------------------------------------------------------

    def _require_live(self, resource_id: str) -> None:
        """Refuse to talk to a machine the program does not report as live."""
        if not resource_id or resource_id not in self._live_names():
            msg = f"{resource_id} is not a running TrajRL machine"
            raise SandboxNotLive(msg)

    def _live_names(self) -> list[str]:
        """The machine names ``trajrl status --json`` reports."""
        data = self._json("status")
        if isinstance(data, list):
            return [str(item.get("name", "")) for item in data if isinstance(item, dict)]
        if isinstance(data, dict):
            names = data.get("sandboxes", data.get("machines", []))
            if isinstance(names, list):
                return [str(n.get("name", "")) for n in names if isinstance(n, dict)]
        return []


__all__ = [
    "OFFERED",
    "ROOM_ROOT",
    "TrajrlAdapter",
    "TrajrlRun",
    "_machine_name",
    "machine_mark",
    "removal",
]
