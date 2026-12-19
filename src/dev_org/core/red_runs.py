"""A failed required check on a pull request, and the comments it leads to (issue #1975).

The value type and its comment texts sit in core-common so the GitHub
adapter can read a red run and write its comments without importing the
hand-back rules, which rank above the gateway (ADR-DEV-012).
``core.ci_handback`` and ``core.red_pr_sweep`` re-export them.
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
    """The first failed job on the PR's current head, or None.

    A run still in progress may yet turn green or be replaced, and a failed
    job on an older commit was answered by the newer push, so both give None.
    """
    if in_progress or not head_sha:
        return None
    for job in jobs:
        if str(job.get("head_sha") or "") == head_sha:
            return RedRun(
                pr=pr,
                check=str(job.get("name") or ""),
                run_id=str(job.get("run_id") or job.get("job_id") or ""),
                head_sha=head_sha,
                log=str(job.get("log") or ""),
                attempt=str(job.get("run_attempt") or ""),
            )
    return None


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
