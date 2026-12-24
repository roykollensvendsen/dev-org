"""The ``sandbox`` command: run one job in a rented room and bring the result home."""

from __future__ import annotations

import os
import shlex
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import service
from dev_org.core.machines_door import GO_SWITCH, JobRequest, SpendRefused
from dev_org.machines_choice import rented_rooms

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable
    from decimal import Decimal

    from dev_org.core.machines_door import JobResult

#: The first job a room runs: the test suite, with a report to bring home.
#: The room's network is closed, so the image must already hold the
#: project's dependencies; ``--offline`` makes a missing one fail at once
#: instead of waiting on a download that cannot happen. Whether the
#: Cathedral image holds them is for its adapter (issue #350) to settle.
DEFAULT_COMMAND = "uv run --offline pytest -q --junitxml=dev-org-results.xml"
DEFAULT_RESULTS = "dev-org-results.xml"
DEFAULT_LIFETIME_S = 2400
DEFAULT_TIMEOUT_S = 1800

_PREFIX = "dev-org sandbox:"
_NOT_LOCAL = "no room was made and nothing runs locally instead."


@dataclass(frozen=True)
class SandboxBackend:
    """A rented-room provider this command can drive, and what a room there costs.

    ``open`` returns the provider's own room adapter, which this command only
    hands on. ``rate_usd_per_hour`` is what one room of ``size`` costs;
    ``None`` when not known, which the spending guard refuses.
    """

    open: Callable[[], object]
    rate_usd_per_hour: Decimal | None
    image: str
    size: str


#: Provider name -> its adapter. Empty until a real adapter lands (the
#: Cathedral adapter is issue #350); a name not here is refused, never run
#: locally instead. Tests put the in-memory ``FakeSandbox`` here.
PROVIDERS: dict[str, SandboxBackend] = {}


def sandbox(args: argparse.Namespace) -> int:
    """Run one job in a rented room and bring the result home (issue #369).

    ``dev-org sandbox run --provider <name>`` packs the repository at
    ``--commit`` (default HEAD) as a git bundle, makes one room with a
    lifetime, a spend cap and a dev-org label, runs ``--command`` (default
    the test suite) in it, brings ``--result`` files home with their SHA-256
    into ``--out`` (default a new directory outside the working tree, made
    only once a room has run), ends the room whatever happened, and prints
    what it cost. A paid run is off until DEVORG_PAID_RUNS=on and needs a
    daily cap; a refused run makes no room and never runs locally instead. A
    run that breaks half-way is reported in one plain line, not a traceback.
    The command reads the go switch, the cap and the database address from
    the owner's environment; none of it, and no other secret, enters the
    room.
    """
    provider = args.provider or ""
    refused = _refusal(provider)
    if refused:
        print(f"{_PREFIX} {refused}; {_NOT_LOCAL}")  # noqa: T201
        return 1
    backend = PROVIDERS[provider]
    journal = None
    try:
        job = _read_job(args)
        # The same journal factory `deliver` uses: PostgreSQL on a hub with
        # credentials, else the in-memory twin, which the spend guard refuses.
        journal = service._durable_operation_journal()
        outcome = _run(job, provider=provider, backend=backend, journal=journal)
    except Exception as error:  # noqa: BLE001 - a broken run is reported plainly, not as a traceback
        print(_failure(error))  # noqa: T201
        return 1
    finally:
        _close(journal)
    _report(outcome, argv=job.argv, commit=job.commit, provider=provider)
    return _exit_code(outcome)


@dataclass(frozen=True)
class _Job:
    """What the options ask for, with a default for each one not given."""

    repo: Path
    commit: str
    argv: list[str]
    results: list[str]
    results_dir: Path | None
    lifetime_s: int
    timeout_s: int


def _read_job(args: argparse.Namespace) -> _Job:
    """The job the options describe, or ``ValueError`` for a value that cannot be used."""
    repo = _working_tree()
    return _Job(
        repo=repo,
        commit=rented_rooms().resolve_commit(repo, args.commit or "HEAD"),
        argv=shlex.split(args.job_command or DEFAULT_COMMAND),
        results=_names(args.result or DEFAULT_RESULTS),
        results_dir=Path(args.out) if args.out else None,
        lifetime_s=int(args.lifetime or DEFAULT_LIFETIME_S),
        timeout_s=int(args.timeout or DEFAULT_TIMEOUT_S),
    )


def _names(listed: str) -> list[str]:
    """The names in a comma-separated list, without blanks."""
    return [name.strip() for name in listed.split(",") if name.strip()]


def _run(job: _Job, *, provider: str, backend: SandboxBackend, journal: object) -> JobResult:
    """Run ``job`` in one new room at ``provider``, once the cap kept in ``journal`` lets it spend."""
    rooms = rented_rooms()
    request = JobRequest(
        backend=provider,
        rate_usd_per_hour=backend.rate_usd_per_hour,
        repo=job.repo,
        commit=job.commit,
        argv=job.argv,
        results=job.results,
        results_dir=job.results_dir,
        key=rooms.new_key(job.commit, uuid.uuid4().hex[:8]),
        image=backend.image,
        size=backend.size,
        lifetime_s=job.lifetime_s,
        timeout_s=job.timeout_s,
    )
    return rooms.run_job(request, sandbox=backend.open(), journal=journal)


def _failure(error: Exception) -> str:
    """What to print when no result came home: a refused spend, a wrong value or a broken run."""
    if isinstance(error, SpendRefused):
        return f"{_PREFIX} {error.reason}; {_NOT_LOCAL}"
    if isinstance(error, ValueError):
        return f"{_PREFIX} {error}; {_NOT_LOCAL}"
    broke = (
        f"{_PREFIX} the run broke: {type(error).__name__}: {error}; a room that was made was "
        "told to end and its cost settled against the day's cap (an unknown cost keeps the "
        "whole reservation counting); nothing runs locally instead."
    )
    return "\n".join([broke, *(f"  {note}" for note in getattr(error, "__notes__", ()))])


def _exit_code(outcome: JobResult) -> int:
    """0 only when the command itself ran, in time, and succeeded."""
    return 0 if outcome.stage == "run" and outcome.exit_code == 0 and not outcome.timed_out else 1


def _refusal(provider: str) -> str:
    """Why no room may be made for ``provider`` before anything else is read, or ``""``."""
    if os.environ.get(GO_SWITCH, "") != "on":
        return f"a run on {provider or 'a rented room'} costs money and stays off until {GO_SWITCH}=on is set"
    if not provider:
        return "name the provider with --provider <name>"
    if provider not in PROVIDERS:
        known = ", ".join(sorted(PROVIDERS)) or "none yet"
        return f"no adapter for provider {provider!r} (adapters: {known})"
    return ""


def _report(outcome: JobResult, *, argv: list[str], commit: str, provider: str) -> None:
    """Print how the job ended, what came home, and what it cost."""
    ran = "could not unpack the bundle" if outcome.stage == "clone" else f"ran `{shlex.join(argv)}`"
    print(f"{_PREFIX} {ran} at {commit[:12]} in room {outcome.resource_id} on {provider}")  # noqa: T201
    late = " (timed out)" if outcome.timed_out else ""
    print(f"  exit code: {outcome.exit_code}{late}")  # noqa: T201
    for line in outcome.output_tail.splitlines()[-20:]:
        print(f"  | {line}")  # noqa: T201
    for name, digest in outcome.results.items():
        where = outcome.results_dir / name if outcome.results_dir else Path(name)
        print(f"  result: {where} sha256={digest} (untrusted)")  # noqa: T201
    for name in outcome.missing:
        print(f"  missing: {name} did not come back")  # noqa: T201
    if outcome.cost_usd is None:
        print(  # noqa: T201
            f"  cost: unknown; the whole reservation of {outcome.reserved_usd} USD keeps counting"
        )
    else:
        print(f"  cost: {outcome.cost_usd} USD (reserved up to {outcome.reserved_usd} USD)")  # noqa: T201


def _close(journal: object) -> None:
    """Close the database connection behind the journal, if it has one."""
    conn = getattr(getattr(journal, "store", None), "conn", None)
    if conn is not None:
        conn.close()


def _working_tree() -> Path:
    """The top of the git working tree the command runs in."""
    found = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    if found.returncode != 0:
        msg = "run it inside a git working tree"
        raise ValueError(msg)
    return Path(found.stdout.strip())
