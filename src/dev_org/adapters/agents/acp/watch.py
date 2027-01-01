"""Watching a running ACP session until it ends or its time runs out (issue #1969).

Slice A2 of the module map: while the engine works, this module polls the
working tree, journals each commit and changed file as it appears, takes
the session's own usage report when it ends, and hands the tree to
``finish`` to decide the delivery's commit. The adapter keeps the state
and the journal; this module only knows how to watch.
"""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess as sp
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.adapters.agents import engine_finish as finish
from dev_org.model.contracts.adapter_contracts.engine import EngineError, SessionUsage

if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass(frozen=True)
class Watch:
    """What watching one session needs: its git, and where each sighting goes."""

    git: Callable[..., str]
    record_commit: Callable[[str], None]
    record_progress: Callable[[str], None]
    #: Finish the attempt: ``(base_sha, touched, *, budget_reached) -> commit sha``.
    finalize: Callable[..., str]
    #: Raise the delivery's cause when a session error names an unknown model.
    refuse_unknown_model: Callable[[BaseException], None]
    #: Take the ended session's usage report.
    take_usage: Callable[[asyncio.Task[object]], None]


def git_runner(workspace: str) -> Callable[..., str]:
    """A git runner bound to the workspace, raising EngineError on failure."""

    def git(*args: str) -> str:
        found = shutil.which("git")
        if not found:
            message = "git is not installed"
            raise EngineError(message)
        done = sp.run(  # noqa: S603 - git with our own arguments
            [found, *args], cwd=workspace, capture_output=True, text=True, timeout=60, check=False
        )
        if done.returncode != 0:
            message = f"git {' '.join(args)} failed: {done.stderr.strip()[-200:]}"
            raise EngineError(message)
        return done.stdout

    return git


async def wait_and_commit(
    watch: Watch, *, budget: str, session_done: asyncio.Task[object] | None = None
) -> str:
    """Wait for the engine's work while its session runs, then ensure commit.

    The ACP SDK's ``prompt()`` blocks until the session finishes, so the
    session runs as a background task and this polls the working tree
    *concurrently* — that is what makes the commit safety net reachable
    (the stalled-delivery root cause). Commits and file changes are
    journaled as they appear (follow shows the delivery moving); when the
    session ends, leftover uncommitted work is committed or the engine's
    own commit is returned. A clean tree at session end means nothing was
    produced.
    """
    budget_s = int(re.sub(r"\D", "", budget) or 300)
    deadline = time.monotonic() + budget_s
    git = watch.git
    # The delivery branch is created from origin/main, never by resetting
    # local main (delivery/workspace.py _ensure_clean_workspace, issue #173). So the
    # "did the engine commit?" baseline must also be origin/main when a
    # remote exists; a stale local main would make head != base_sha at
    # session start, journaling the base commit as the engine's own and
    # dropping the engine's working-tree changes (issue #188).
    base_ref = "origin/main" if git("remote").strip() else "main"
    base_sha = git("rev-parse", base_ref).strip()
    # The set of files the engine touched this run. Only these are ever
    # staged when a leftover commit is needed: never ``git add -A``, which
    # would sweep unrelated edits into the delivery (issue #251).
    touched: set[str] = set()
    while time.monotonic() < deadline:
        _observe(watch, base_sha, touched)
        if session_done is not None:
            if await session_still_running(session_done, watch.refuse_unknown_model):
                continue  # the engine is still working; keep polling
            # The session is done; take its own usage report so the one
            # ``session.usage`` record of this session can carry it.
            watch.take_usage(session_done)
        else:
            # No live session (a test double): poll on a fixed cadence.
            await asyncio.sleep(5)
        _last_look(watch, touched)
        return watch.finalize(base_sha, touched, budget_reached=False)
    # The budget ran out while the engine was still working: the delivery
    # is partial, never finished-looking. The produced commit and any
    # leftover engine work are preserved, and the runner is told to open a
    # draft PR with a split request instead of closing the issue.
    if session_done is not None:
        watch.take_usage(session_done)
    _last_look(watch, touched)
    return watch.finalize(base_sha, touched, budget_reached=True)


def _last_look(watch: Watch, touched: set[str]) -> None:
    """Add the files the engine wrote since the last look, which may be seconds old (issue #5910).

    Without it, a file written in those seconds was not the engine's, so it
    stayed uncommitted and the attempt failed with its work only stashed.
    The finish journals the engine's own commit, so only the files are read here.
    """
    touched.update(finish.status_files(watch.git("status", "--porcelain")))


def _observe(watch: Watch, base_sha: str, touched: set[str]) -> None:
    """Journal one look at the tree: the engine's commit and its changed files."""
    head = watch.git("rev-parse", "HEAD").strip()
    status = watch.git("status", "--porcelain").strip()
    if head != base_sha:
        # The engine committed on its own — the expected path. Journal
        # the commit as verified progress, but do not return yet: the
        # session may still be working, and returning would cancel it.
        watch.record_commit(head)
    if status:
        # Record the observed change so follow_run can report honest,
        # source-verified progress: the files the engine has touched.
        watch.record_progress(status)
        touched.update(finish.status_files(status))


async def session_still_running(
    session_done: asyncio.Task[object], refuse_unknown_model: Callable[[BaseException], None]
) -> bool:
    """Whether the session is still working; a failed session is EngineError.

    Returns True when the session has not finished yet (keep polling).
    A session that raised is surfaced as EngineError, or as
    ModelUnknownError when the cause is a model the provider does not
    know (DEL-R41); a finished one returns False so the caller finalizes
    the delivery.
    """
    try:
        await asyncio.wait_for(asyncio.shield(session_done), timeout=5)
    except TimeoutError:
        return True  # still working
    except Exception as error:  # noqa: BLE001 - every session failure is a delivery failure
        refuse_unknown_model(error)
        msg = f"the engine session failed: {error}"
        raise EngineError(msg) from None
    return False


def prompt_usage(session_done: asyncio.Task[object], *, started: float | None, retries: int) -> SessionUsage:
    """A finished session's own usage report.

    The ACP ``prompt`` result carries the provider's own token counts when
    the engine reports them (``input_tokens``/``output_tokens``, LOG-R24);
    dev-org's own clock measured the session's latency. Best-effort: a
    session that ended without a result, or that reported no usage, leaves
    the figures unknown rather than fabricated, and never raises into the
    delivery (a usage failure never changes the work, A28).
    """
    usage = None
    try:
        response = session_done.result()
        usage = getattr(response, "usage", None)
    except Exception:  # noqa: BLE001 - a session with no result reports no usage
        usage = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    if usage is not None:
        tokens_in = _usage_int(getattr(usage, "input_tokens", None))
        tokens_out = _usage_int(getattr(usage, "output_tokens", None))
    latency_ms: int | None = None
    if started is not None:
        latency_ms = round((time.monotonic() - started) * 1000)
    return SessionUsage(tokens_in=tokens_in, tokens_out=tokens_out, latency_ms=latency_ms, retries=retries)


def _usage_int(value: object) -> int | None:
    """One integer part of a usage reply, ``None`` when it is not a number."""
    if isinstance(value, bool):
        return None
    return value if isinstance(value, int) else None
