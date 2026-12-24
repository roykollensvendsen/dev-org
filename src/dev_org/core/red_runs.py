"""What a red CI run looks like, shared by the loop and its GitHub adapter (issue #1975).

The red-CI step (``core.ci_handback``) and the red pull request sweep
(``core.red_pr_sweep``) decide what to do with a failed check; the GitHub
adapter (``gateway.github_ci_handback``) reads the jobs and writes the
comments. Both need the same value type, the rule that picks the failed job
on the current head, and the comments' text. They live here, in the core's
common layer, so the adapter never imports the loop's rules upward
(ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: How many turns one pull request gets for its red runs.
MAX_TURNS = 2


@dataclass(frozen=True)
class RedRun:
    """One failed required check on a pull request's current head."""

    pr: str
    check: str
    run_id: str
    head_sha: str
    log: str = ""
    attempt: str = ""


def red_run(
    *, pr: str, head_sha: str, jobs: Iterable[Mapping[str, object]], in_progress: bool
) -> RedRun | None:
    """The first failed required job on the PR's current head, or None.

    A run still in progress may yet turn green or be replaced, and a failed
    job on an older commit was answered by the newer push, so both give None.

    A job marked ``required: False`` never makes a red run on its own, but its
    log comes first in the red run's log (issue #3483): CI's required gate
    ``checks (3.14)`` only says a test group failed, and the group's own job
    names the failed test. On 23 December PR #3447 went back to its engine
    with the gate's log alone, so the engine had no test to fix.
    """
    if in_progress or not head_sha:
        return None
    on_head = [job for job in jobs if _text(job, "head_sha") == head_sha]
    gates = [job for job in on_head if _required(job)]
    if not gates:
        return None
    gate = gates[0]
    return RedRun(
        pr=pr,
        check=_text(gate, "name"),
        run_id=_text(gate, "run_id") or _text(gate, "job_id"),
        head_sha=head_sha,
        log=_joined_log(gate, on_head),
        attempt=_text(gate, "run_attempt"),
    )


def _joined_log(gate: Mapping[str, object], on_head: Iterable[Mapping[str, object]]) -> str:
    """The logs of the failed jobs no rule requires, then the gate's own log."""
    logs = [_text(job, "log") for job in on_head if not _required(job)] + [_text(gate, "log")]
    return "\n".join(filter(None, logs))


def _required(job: Mapping[str, object]) -> bool:
    """Whether a failed job counts as a red required check; only ``required: False`` says no."""
    return job.get("required") is not False


def _text(job: Mapping[str, object], field: str) -> str:
    """One field of a job as text; empty when the job lacks it or holds nothing there."""
    return str(job.get(field) or "")


def give_up_comment(red: RedRun) -> str:
    """The comment a PR gets when its CI turns are spent."""
    return (
        f"The required check `{red.check}` still fails on {red.head_sha[:12]} after "
        f"{MAX_TURNS} turns handed back to the engine. This pull request is now `partial`, "
        "and its issue may be picked again."
    )


def partial_release_comment(pr: str, checks: Iterable[str]) -> str:
    """The comment a red ``partial`` PR, and its issue, get when the PR is closed (issue #1504)."""
    named = ", ".join(f"`{check}`" for check in checks) or "a required check"
    return (
        f"PR #{pr} is `partial` and still red on its head ({named}), with nothing running. "
        f"It is closed so its issue can be picked again; PR #{pr} is the earlier attempt, "
        "and its work is kept under a `partial/` tag."
    )


def failed_tests(log: str) -> list[str]:
    """The ``FAILED <test> - <message>`` lines of a pytest log, each once, in order (issue #3625)."""
    found = [line.strip() for line in log.splitlines() if line.strip().startswith("FAILED ")]
    return list(dict.fromkeys(line.removeprefix("FAILED ") for line in found))


def relief_comment(pr: str, waited_s: float, failures: Iterable[str]) -> str:
    """The comment a red PR, and its issue, get when its hand-back brought no rework (issue #3625)."""
    named = (
        "\n".join(f"- `{failure}`" for failure in failures) or "- a required check (no test named in the log)"
    )
    return (
        f"PR #{pr} was red and handed back to its engine, and no new commit came in "
        f"{round(waited_s / 3600, 1)} h. It is closed so its issue can be picked again; "
        f"the branch is kept, so PR #{pr} can be reopened. What failed:\n\n{named}"
    )
