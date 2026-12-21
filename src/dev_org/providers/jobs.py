"""Run one job in a rented room and bring its result home.

Implements issue #369 (epic #198; specification 7.2, ADR-DEV-024).

``run_job`` is the whole round trip for one keyless job, such as the test
suite at one commit:

1. The repository is packed at the given commit as a git bundle, on the
   hub, before anything costs money.
2. The most the room can cost is reserved through ``SpendGuard`` (issue
   #345). Without the paid-run go, without a cap, or with the day's cap
   reached, ``SpendRefused`` is raised and no room is made. Nothing here
   runs the job locally instead; that is the caller's rule to keep too.
3. One room is made through ``SandboxIO`` with a lifetime, a spend cap equal
   to the reservation, a closed network and a ``dev-org`` label.
4. The bundle is put in, cloned, and the one command runs in the clone.
5. Each named result file is fetched with the SHA-256 of what arrived.
6. The room is ended in ``finally``, whatever happened, and what it cost
   (or that the cost is unknown) is settled against the reservation. When
   ``create`` fails, a room the provider made anyway (its answer lost on
   the way back) is looked up under the job's key and ended as well.

The room holds no secret. Nothing here reads the hub's environment: the
argument lists are the clone and the caller's command, the one file put in
is the bundle, and ``SandboxIO.exec`` has no way to pass an environment.

What comes back is untrusted data. Result files are written only under the
caller's results directory, which may not lie inside the repository's
working tree, and only under plain file names the caller chose, where no
file or link stands yet, so a result never overwrites a file or follows a
link into the tree; the bytes are never read as code here. Without a
results directory, a fresh one is made only once a room has run. A matching hash proves an undamaged transfer,
not an honest room.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import tempfile
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.providers.sandbox_io import SandboxSpec

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.providers.sandbox_io import ExecResult, SandboxIO
    from dev_org.providers.spend import Reservation, SpendGuard

#: Every room this module makes is created under a key with this prefix, so
#: ``SandboxIO.live`` can list what is still running and billed.
KEY_PREFIX = "devorg-job-"

#: The label every room carries, so the provider's usage can be read per job.
LABEL = ("dev-org", "sandbox-run")

#: Where the bundle and the clone sit inside the room.
ROOM_BUNDLE = "/work/repo.bundle"
ROOM_CHECKOUT = "/work/repo"

#: The branch the commit is carried under inside the bundle.
_BUNDLE_BRANCH = "job"

#: How long the clone inside the room may take.
_CLONE_TIMEOUT_S = 600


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


def new_key(commit: str, nonce: str) -> str:
    """The idempotency key a room for this commit is created under."""
    return f"{KEY_PREFIX}{commit[:12]}-{nonce}"


def resolve_commit(repo: Path, ref: str) -> str:
    """The full commit id ``ref`` names in ``repo``, or raise ``ValueError``."""
    found = subprocess.run(  # noqa: S603 - fixed git argv, no shell
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    if found.returncode != 0:
        msg = f"{ref!r} is not a commit in {repo}"
        raise ValueError(msg)
    return found.stdout.strip()


def bundle_commit(repo: Path, commit: str, dest: Path) -> Path:
    """Pack ``commit`` of ``repo`` and its history as one git bundle at ``dest``.

    A bundle needs a ref to carry, and the hub's own refs are not touched to
    make one: the commit is fetched into a throwaway bare repository beside
    the bundle and carried there as ``job``.
    """
    scratch = dest.parent / "bundle-scratch.git"
    steps = (
        ["git", "init", "--quiet", "--bare", str(scratch)],
        ["git", "-C", str(scratch), "fetch", "--quiet", str(repo), f"{commit}:refs/heads/{_BUNDLE_BRANCH}"],
        ["git", "-C", str(scratch), "bundle", "create", "--quiet", str(dest), f"refs/heads/{_BUNDLE_BRANCH}"],
    )
    for argv in steps:
        done = subprocess.run(argv, capture_output=True, text=True, check=False)  # noqa: S603
        if done.returncode != 0:
            msg = f"could not bundle {commit} of {repo}: {shlex.join(argv[:4])} said {done.stderr.strip()}"
            raise RuntimeError(msg)
    return dest


def run_job(  # noqa: PLR0913 - one call is the whole round trip
    *,
    sandbox: SandboxIO,
    guard: SpendGuard,
    backend: str,
    rate_usd_per_hour: Decimal | None,
    repo: Path,
    commit: str,
    argv: Sequence[str],
    results: Sequence[str],
    results_dir: Path | None,
    key: str,
    image: str,
    size: str,
    lifetime_s: int,
    timeout_s: int,
) -> JobResult:
    """Run ``argv`` at ``commit`` in one rented room and bring ``results`` home.

    Raises ``SpendRefused`` before any room is made when the guard says no,
    and ``ValueError`` for a results directory inside the working tree, a
    result name that is not a plain file name, or a result path where a file
    or link already stands. ``results_dir=None`` makes a fresh directory
    once a room has run, so a refused run leaves nothing behind. Once a room
    is made it is ended whatever happens, and the reservation is settled;
    when ending or settling fails while the job was already failing, that
    failure is added as a note to the job's error instead of replacing it.
    """
    if not key.startswith(KEY_PREFIX):
        msg = f"a job key starts with {KEY_PREFIX!r}, so leftover rooms can be listed; not {key!r}"
        raise ValueError(msg)
    for name in results:
        if not name or Path(name).name != name or name in {".", ".."}:
            msg = f"a result is a plain file name in the checkout, not {name!r}"
            raise ValueError(msg)
    if results_dir is not None:
        _check_results_dir(repo, results_dir)
        for name in results:
            _check_free(results_dir / name)
    with tempfile.TemporaryDirectory(prefix="dev-org-bundle-") as work:
        bundle = bundle_commit(repo, commit, Path(work) / "repo.bundle")
        reservation = guard.reserve(
            backend=backend, key=key, rate_usd_per_hour=rate_usd_per_hour, lifetime_s=lifetime_s
        )
        spec = SandboxSpec(
            image=image,
            size=size,
            network="deny_all",
            lifetime_s=lifetime_s,
            cap_usd=reservation.reserved_usd,
            labels=(LABEL, ("dev-org-key", key)),
        )
        return _in_room(
            sandbox=sandbox,
            guard=guard,
            reservation=reservation,
            spec=spec,
            bundle=bundle,
            argv=argv,
            results=results,
            results_dir=results_dir,
            repo=repo,
            timeout_s=timeout_s,
        )


def _in_room(  # noqa: PLR0913 - the steps between create and end
    *,
    sandbox: SandboxIO,
    guard: SpendGuard,
    reservation: Reservation,
    spec: SandboxSpec,
    bundle: Path,
    argv: Sequence[str],
    results: Sequence[str],
    results_dir: Path | None,
    repo: Path,
    timeout_s: int,
) -> JobResult:
    """Create the room, work in it, and end it and settle in ``finally``."""
    resource_id = ""
    failure: BaseException | None = None
    try:
        resource_id = sandbox.create(spec=spec, idempotency_key=reservation.key)
        sandbox.put(resource_id=resource_id, local=bundle, remote=ROOM_BUNDLE)
        clone = sandbox.exec(
            resource_id=resource_id,
            argv=["git", "clone", "--quiet", "--branch", _BUNDLE_BRANCH, ROOM_BUNDLE, ROOM_CHECKOUT],
            timeout_s=_CLONE_TIMEOUT_S,
        )
        if clone.exit_code != 0 or clone.timed_out:
            done = _result(
                resource_id=resource_id,
                stage="clone",
                ran=clone,
                fetched={},
                missing=tuple(results),
                results_dir=results_dir,
                reservation=reservation,
            )
        else:
            ran = sandbox.exec(
                resource_id=resource_id, argv=list(argv), timeout_s=timeout_s, cwd=ROOM_CHECKOUT
            )
            results_dir, fetched, missing = _fetch(sandbox, resource_id, results, results_dir, repo)
            done = _result(
                resource_id=resource_id,
                stage="run",
                ran=ran,
                fetched=fetched,
                missing=missing,
                results_dir=results_dir,
                reservation=reservation,
            )
    except BaseException as error:
        failure = error
        raise
    finally:
        cost = _end_and_settle(sandbox, guard, reservation, resource_id, failure)
    return replace(done, cost_usd=cost)


def _end_and_settle(
    sandbox: SandboxIO,
    guard: SpendGuard,
    reservation: Reservation,
    resource_id: str,
    failure: BaseException | None,
) -> Decimal | None:
    """End the job's room and settle its cost, whatever happened before.

    Without a room id, because ``create`` failed, the room may still have
    been made with the answer lost on the way back; it is looked up under
    the job's own key and ended too. The reservation is settled even when
    ending fails: then the cost is unknown and the whole reservation keeps
    counting. A failure here never hides ``failure``, the job's own error:
    it is added to that error as a note, and raised only when the job itself
    went well.
    """
    costs, problems = _end_rooms(sandbox, reservation.key, resource_id)
    cost = _total_cost(costs)
    try:
        guard.settle(reservation, cost)
    except Exception as error:  # noqa: BLE001 - recorded below, never swallowed
        problems.append(error)
    if failure is not None:
        for problem in problems:
            failure.add_note(f"while ending the room and settling its cost: {problem!r}")
        return cost
    if problems:
        raise problems[0]
    return cost


def _end_rooms(
    sandbox: SandboxIO, key: str, resource_id: str
) -> tuple[list[Decimal | None], list[Exception]]:
    """Each of the job's rooms ended, with its cost (``None`` where unknown) and what failed on the way."""
    # Without a room id the rooms are looked up under the job's key; a failed
    # lookup counts as one room of unknown cost.
    problems: list[Exception] = []
    costs: list[Decimal | None] = []
    rooms = [resource_id] if resource_id else []
    if not resource_id:
        try:
            rooms = sandbox.live(prefix=key)
        except Exception as error:  # noqa: BLE001 - returned to the caller, never swallowed
            problems.append(error)
            costs.append(None)
    for room in rooms:
        try:
            costs.append(sandbox.end(room))
        except Exception as error:  # noqa: BLE001 - returned to the caller, never swallowed
            problems.append(error)
            costs.append(None)
    return costs, problems


def _total_cost(costs: list[Decimal | None]) -> Decimal | None:
    """The rooms' summed cost, or ``None`` when no room was ended or any one cost is unknown."""
    # No room found after a failed create leaves the cost unknown too: the
    # provider cannot be asked, so the whole reservation keeps counting.
    if not costs or any(c is None for c in costs):
        return None
    return sum((c for c in costs if c is not None), Decimal(0))


def _fetch(
    sandbox: SandboxIO,
    resource_id: str,
    results: Sequence[str],
    results_dir: Path | None,
    repo: Path,
) -> tuple[Path, dict[str, str], tuple[str, ...]]:
    """Copy each result file home; a file the room lacks is missing, not an error.

    Without a results directory a fresh one is made here, after the room has
    run. Each path is checked again just before it is written, so a file or
    link that appeared since the start is never overwritten or followed.
    """
    if results_dir is None:
        results_dir = Path(tempfile.mkdtemp(prefix="dev-org-sandbox-"))
    results_dir.mkdir(parents=True, exist_ok=True)
    _check_results_dir(repo, results_dir)
    fetched: dict[str, str] = {}
    missing: list[str] = []
    for name in results:
        _check_free(results_dir / name)
        try:
            fetched[name] = sandbox.get(
                resource_id=resource_id, remote=f"{ROOM_CHECKOUT}/{name}", local=results_dir / name
            )
        except FileNotFoundError:
            missing.append(name)
    return results_dir, fetched, tuple(missing)


def _result(  # noqa: PLR0913 - a plain record of what happened
    *,
    resource_id: str,
    stage: str,
    ran: ExecResult,
    fetched: dict[str, str],
    missing: tuple[str, ...],
    results_dir: Path | None,
    reservation: Reservation,
) -> JobResult:
    """The job's record; its cost is filled in once the room has ended."""
    return JobResult(
        resource_id=resource_id,
        stage=stage,
        exit_code=ran.exit_code,
        timed_out=ran.timed_out,
        output_tail=ran.output_tail,
        results=fetched,
        missing=missing,
        results_dir=results_dir,
        reserved_usd=reservation.reserved_usd,
        cost_usd=None,
    )


def _check_results_dir(repo: Path, results_dir: Path) -> None:
    """Refuse to put untrusted results anywhere inside the working tree."""
    tree = repo.resolve()
    target = results_dir.resolve()
    if target == tree or target.is_relative_to(tree):
        msg = f"results are untrusted and kept apart from the working tree; {results_dir} is inside {repo}"
        raise ValueError(msg)


def _check_free(path: Path) -> None:
    """Refuse a result path where a file or a link already stands."""
    if os.path.lexists(path):
        msg = f"a result is never written over what is already there, and {path} is already there"
        raise ValueError(msg)


__all__ = [
    "KEY_PREFIX",
    "LABEL",
    "ROOM_BUNDLE",
    "ROOM_CHECKOUT",
    "JobResult",
    "bundle_commit",
    "new_key",
    "resolve_commit",
    "run_job",
]
