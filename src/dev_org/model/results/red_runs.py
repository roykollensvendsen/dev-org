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

#: The comment on a red pull request no engine owns, handed to the owner (issue #4418).
OWNER_NOTE = (
    "CI is red on this pull request, and its branch names no delivery, so no engine can take it back. "
    "It waits for you now: fix it, or close it."
)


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
    """The logs of the head's other failed jobs, then the gate's own log.

    Every other failed job counts, required or not (issue #4103): when the
    loop's token cannot read the branch protection, no check is known as
    required, so the test groups come marked required too. Reading only the
    unrequired ones then left the gate's log alone, and 360 hand-backs
    named no test.
    """
    logs = [_text(job, "log") for job in on_head if job is not gate] + [_text(gate, "log")]
    return "\n".join(filter(None, logs))


def _required(job: Mapping[str, object]) -> bool:
    """Whether a failed job counts as a red required check; only ``required: False`` says no."""
    return job.get("required") is not False


def _text(job: Mapping[str, object], field: str) -> str:
    """One field of a job as text; empty when the job lacks it or holds nothing there."""
    return str(job.get(field) or "")


#: The checks' key naming the failed tests that main's latest run fails too (issue #4491).
MAIN_RED = "red_on_main"

#: The words that open a pull request's note that it waits for main (issue #4492 counts them).
WAITS_FOR_MAIN = "Waits for main:"


def known_red(failing: Iterable[str], on_main: Iterable[str]) -> tuple[str, ...]:
    """The failing tests when main fails every one of them too; empty when any is the change's own.

    On 23 December main was red for an hour from a test no pull request had
    touched, and every delivery tested then was closed or handed back for it.
    A test main fails is known-red; any other failing test stays the change's.
    """
    tests = tuple(dict.fromkeys(failing))
    if not tests or not set(on_main).issuperset(tests):
        return ()
    return tests


def waits_for_main(verification: Mapping[str, object]) -> bool:
    """Whether the checks failed only main's known-red tests (issue #4491)."""
    return bool(verification.get(MAIN_RED))


def waits_for_main_lines(verification: Mapping[str, object]) -> list[str]:
    """The pull request's note that it fails only main's tests and waits for main; empty otherwise."""
    tests = verification.get(MAIN_RED)
    if not tests or not isinstance(tests, list):
        return []
    named = ", ".join(f"`{test}`" for test in tests)
    return [f"- {WAITS_FOR_MAIN} the only failing tests ({named}) fail on main too, not from this change."]


def give_up_comment(red: RedRun) -> str:
    """The comment a PR gets when its CI turns are spent."""
    return (
        f"The required check `{red.check}` still fails on {red.head_sha[:12]} after "
        f"{MAX_TURNS} turns handed back to the engine. This pull request is now `partial`, "
        "and its issue may be picked again."
    )


def relief_comment(red: RedRun, waited_s: float) -> str:
    """The comment a red pull request and its issue get when no rework came after its hand-back (issue #3625).

    It names each failing test with its message, as pytest's summary lines
    give them, or the log's last lines when the log names no test.
    """
    lines = red.log.splitlines()
    failed = [line.strip() for line in lines if line.lstrip().startswith(("FAILED ", "ERROR "))]
    shown = "\n".join(failed or [line.rstrip() for line in lines[-10:]]) or "(no log)"
    return (
        f"PR #{red.pr} went back to its engine red on {red.head_sha[:12]} (`{red.check}`), "
        f"and no new commit came in {int(waited_s // 60)} minutes. It is closed so its issue "
        f"can be picked again; its branch is kept, so the pull request can be reopened.\n\n"
        f"```\n{shown}\n```"
    )


def partial_release_comment(pr: str, checks: Iterable[str]) -> str:
    """The comment a red ``partial`` PR, and its issue, get when the PR is closed (issue #1504)."""
    named = ", ".join(f"`{check}`" for check in checks) or "a required check"
    return (
        f"PR #{pr} is `partial` and still red on its head ({named}), with nothing running. "
        f"It is closed so its issue can be picked again; PR #{pr} is the earlier attempt, "
        "and its work is kept under a `partial/` tag."
    )
