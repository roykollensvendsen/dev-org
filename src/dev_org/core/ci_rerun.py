"""Rerun a CI run once when it failed while setting up, not in a test.

A required check can fail before any test runs: the runner cannot pull a
container image, or the runner itself breaks. Nothing in the change is wrong
then, and the merge pass should not pass the pull request over as red. This
module decides, from the failed jobs the gateway reads (their failed steps
and the tail of their log), whether the failure was in setting up the job,
and asks the gateway to rerun the failed jobs once (issue #1076).

"Once" is read from GitHub itself: a run whose attempt number is already 2
or higher has been rerun on the same head commit, so a second setup failure
is reported as before. A new push starts at attempt 1 again.

The core only knows the contract: a gateway that offers
``failed_check_jobs(pr=...)`` and ``rerun_failed_jobs(run_id=...)``. A gateway
without them keeps the old behaviour.

A required check that was cancelled is rerun once for each head commit too
(issue #4597), through ``cancelled_check_jobs(pr=...)`` and
``rerun_whole_run(run_id=...)``. The merge state remembers that rerun.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal, cast

_LOG = logging.getLogger(__name__)

#: The steps GitHub Actions runs to prepare a job, before any of its own steps.
SETUP_STEPS = frozenset(
    {
        "set up job",
        "initialize containers",
        "set up runner",
        "start containers",
        "pull images",
    }
)

#: Log lines that name a failure of the CI machinery rather than of the change.
INFRASTRUCTURE_PATTERNS = (
    re.compile(r"failed to resolve reference", re.IGNORECASE),
    re.compile(r"failed to fetch (oauth|anonymous) token", re.IGNORECASE),
    re.compile(r"toomanyrequests", re.IGNORECASE),
    re.compile(r"error response from daemon", re.IGNORECASE),
    re.compile(r"docker pull .* failed", re.IGNORECASE),
    re.compile(r"the runner has received a shutdown signal", re.IGNORECASE),
    re.compile(r"lost communication with the server", re.IGNORECASE),
    re.compile(r"no space left on device", re.IGNORECASE),
)

#: The attempt number of a run that has already been rerun once.
_RERUN_ATTEMPT = 2

FailureKind = Literal["setup", "test", "unknown"]


def classify_job(job: Mapping[str, object]) -> FailureKind:
    """Whether one failed job broke in setting up, in a test step, or unknown.

    A failed step of the job's own (anything but GitHub's setup steps) makes
    it a test failure, whatever the log says. Otherwise a failed setup step,
    or a log line that names the CI machinery, makes it a setup failure.
    """
    steps = [str(step).strip().lower() for step in _sequence(job.get("failed_steps"))]
    if any(step not in SETUP_STEPS for step in steps):
        return "test"
    if steps:
        return "setup"
    log = str(job.get("log") or "")
    if any(pattern.search(log) for pattern in INFRASTRUCTURE_PATTERNS):
        return "setup"
    return "unknown"


def rerun_setup_failure(
    gateway: object,
    *,
    pr: str,
    record: Callable[[str, dict[str, object], str], None],
) -> bool:
    """Rerun a PR's failed jobs once when every one failed in setup.

    Returns True when a rerun was asked for, so the caller waits for the new
    run instead of passing the PR over. ``record`` journals why. Returns False
    (the failure is reported as before) when the gateway cannot tell, a job
    failed in a test, or the run was already rerun on this head commit.
    """
    read = getattr(gateway, "failed_check_jobs", None)
    rerun = getattr(gateway, "rerun_failed_jobs", None)
    if not callable(read) or not callable(rerun):
        return False
    jobs = _read_failed_jobs(read, pr)
    run_ids = _runs_to_rerun(jobs, pr)
    if not run_ids:
        return False
    for run_id in run_ids:
        rerun(run_id=run_id)
    _record_rerun(record, pr=pr, jobs=jobs, run_ids=run_ids)
    return True


def _read_failed_jobs(read: Callable[..., object], pr: str) -> list[Mapping[str, object]]:
    """The PR's failed jobs, or none when the gateway cannot read them."""
    try:
        return [job for job in _sequence(read(pr=pr)) if isinstance(job, Mapping)]
    except (RuntimeError, OSError, TypeError, ValueError) as error:
        _LOG.warning("failed jobs of PR #%s unreadable: %s", pr, error)
        return []


def _runs_to_rerun(jobs: Sequence[Mapping[str, object]], pr: str) -> list[str]:
    """The runs to rerun, or none when a job gives a reason not to."""
    if any(classify_job(job) != "setup" for job in jobs):
        return []
    if any(_as_int(job.get("run_attempt")) >= _RERUN_ATTEMPT for job in jobs):
        _LOG.info("PR #%s failed in setup again on the same head; not rerun twice", pr)
        return []
    return sorted({str(job.get("run_id")) for job in jobs if job.get("run_id")})


def _record_rerun(
    record: Callable[[str, dict[str, object], str], None],
    *,
    pr: str,
    jobs: Sequence[Mapping[str, object]],
    run_ids: list[str],
) -> None:
    """Journal which checks were rerun, on which head commit, and why."""
    checks = sorted(str(job.get("name") or "") for job in jobs)
    head = str(jobs[0].get("head_sha") or "")
    message = (
        f"reran the failed jobs of PR #{pr} once: {', '.join(checks)} failed in setting up "
        "the job (image pull or runner), not in a test"
    )
    record("merge.ci_rerun", {"pr": pr, "head_sha": head, "checks": checks, "runs": run_ids}, message)


#: What became of a PR whose required checks are red: ``rerun`` when its cancelled
#: checks run again, ``twice`` when the rerun was cancelled too, ``failed`` otherwise.
CancelledOutcome = Literal["rerun", "twice", "failed"]


def rerun_cancelled_checks(
    gateway: object,
    *,
    pr: str,
    failed: Sequence[str],
    asked: MutableMapping[str, str],
    record: Callable[[str, dict[str, object], str], None],
) -> CancelledOutcome:
    """Rerun a PR's required checks once per head when all that is wrong is that they were cancelled.

    ``failed`` names every red required check, cancelled ones included; one
    that is not among the gateway's cancelled jobs really failed (issue #4597).
    ``asked`` remembers, for each PR, the head and the run attempts already
    rerun. Attempts it knows are waited for, since GitHub may still show them;
    any other cancelled attempt on that head is the rerun, cancelled again.
    """
    rerun = getattr(gateway, "rerun_whole_run", None)
    jobs = _only_cancelled(gateway, pr, failed)
    if not jobs or not callable(rerun):
        return "failed"
    head = str(jobs[0].get("head_sha") or "")
    asked_head, _, attempts = asked.get(pr, "").partition(":")
    if asked_head == head:
        return "rerun" if _attempts(jobs).issubset(attempts.split(",")) else "twice"
    accepted = _accepted_runs(rerun, pr, jobs)
    if not accepted:
        return "failed"
    again = [job for job in jobs if str(job.get("run_id")) in accepted]
    asked[pr] = f"{head}:{','.join(sorted(_attempts(again)))}"
    checks = sorted(str(job.get("name")) for job in again)
    payload = {"pr": pr, "head_sha": head, "checks": checks, "runs": accepted, "cancelled": True}
    record("merge.ci_rerun", payload, f"reran PR #{pr} once: {', '.join(checks)} was cancelled, not failed")
    return "rerun"


def _only_cancelled(gateway: object, pr: str, failed: Sequence[str]) -> list[Mapping[str, object]]:
    """The PR's cancelled required jobs, or none when a check in ``failed`` is not among them."""
    read = getattr(gateway, "cancelled_check_jobs", None)
    jobs = _read_failed_jobs(read, pr) if callable(read) else []
    return jobs if {str(job.get("name")) for job in jobs}.issuperset(failed) else []


def _attempts(jobs: Sequence[Mapping[str, object]]) -> set[str]:
    """The run attempts the jobs belong to, each as ``<run>/<attempt>``."""
    return {f"{job.get('run_id')}/{job.get('run_attempt')}" for job in jobs}


def _accepted_runs(rerun: Callable[..., object], pr: str, jobs: Sequence[Mapping[str, object]]) -> list[str]:
    """Ask for each job's run again; the runs GitHub took, since it refuses one still going."""
    accepted: list[str] = []
    for run_id in sorted({str(job.get("run_id")) for job in jobs if job.get("run_id")}):
        try:
            rerun(run_id=run_id)
        except (RuntimeError, OSError) as error:
            _LOG.warning("cancelled run %s of PR #%s was not rerun: %s", run_id, pr, error)
        else:
            accepted.append(run_id)
    return accepted


#: How long a required check may stay unfinished before it counts as hung.
#: Shorter than the stall watch's sixty minutes, so the rerun comes first (issue #3203).
HUNG_AFTER = timedelta(minutes=45)

_UNFINISHED = frozenset({"queued", "in_progress", "pending", "waiting", "requested"})


def hung_runs(jobs: Sequence[Mapping[str, object]], now: datetime) -> list[str]:
    """The runs whose unfinished jobs started longer ago than the hung bound.

    A run already rerun on this head commit is never named again.
    """
    hung = {str(job.get("run_id")) for job in jobs if _is_hung(job, now) and job.get("run_id")}
    return sorted(hung)


def _is_hung(job: Mapping[str, object], now: datetime) -> bool:
    if str(job.get("status") or "").lower() not in _UNFINISHED:
        return False
    # GitHub can leave a concluded job marked in progress; it finished (issue #3525).
    if job.get("conclusion"):
        return False
    if _as_int(job.get("run_attempt")) >= _RERUN_ATTEMPT:
        return False
    # A job still queued has no start; its creation time counts instead (issue #3270).
    started = _when(job.get("started_at") or job.get("created_at"))
    return started is not None and now - started >= HUNG_AFTER


def rerun_hung_checks(
    gateway: object,
    *,
    pr: str,
    now: datetime,
    record: Callable[[str, dict[str, object], str], None],
) -> bool:
    """Cancel and rerun once a PR's required checks that never finished.

    Returns True when a rerun was asked for. A gateway without
    ``unfinished_check_jobs(pr=...)`` and ``restart_run(run_id=...)`` keeps the old behaviour.
    """
    read = getattr(gateway, "unfinished_check_jobs", None)
    restart = getattr(gateway, "restart_run", None)
    if not callable(read) or not callable(restart):
        return False
    jobs = _read_failed_jobs(read, pr)
    run_ids = hung_runs(jobs, now)
    for run_id in run_ids:
        restart(run_id=run_id)
    if run_ids:
        checks = sorted(str(job.get("name") or "") for job in jobs if str(job.get("run_id")) in run_ids)
        message = f"restarted the hung checks of PR #{pr} once: {', '.join(checks)} never finished"
        record("merge.ci_rerun", {"pr": pr, "checks": checks, "runs": run_ids, "hung": True}, message)
    return bool(run_ids)


def _when(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _sequence(value: object) -> Sequence[object]:
    if isinstance(value, (list, tuple)):
        return cast("Sequence[object]", value)
    return ()


def _as_int(value: object) -> int:
    try:
        return int(cast("int", value))
    except TypeError, ValueError:
        return 0
