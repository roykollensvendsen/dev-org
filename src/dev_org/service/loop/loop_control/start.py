"""The loop's one look, its restart and its drain lines (issue #2303, slice S13b).

``dev-org start --once`` looks once at the board, ``dev-org update`` and
``dev-org restart`` wait for a clean drain, and the drain lines say what is
still live. These moved here from the service. The caller hands in
the attempt parts (reading the stored attempts, running one seamed look,
building the board loop) as :class:`AttemptParts`, so loop control never
imports the attempts or the service (issues #2493, #5088).
"""

from __future__ import annotations

import contextlib
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from dev_org.core.board.loop import loop_lock as _loop_lock
from dev_org.core.board.loop.limits import LimitsError
from dev_org.core.run.sessions.live_sessions import live_engine_session_from_trace
from dev_org.foundation.state import forms, generations
from dev_org.model.contracts.adapter_contracts.seam_names import BOARD_DIR_ENV, GITHUB_DIR_ENV, SCRIPT_ENV
from dev_org.service import settings
from dev_org.service.loop import loop_events
from dev_org.service.loop.loop_control import restart as _restart
from dev_org.service.settings import load_limits as _load_limits

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable
    from pathlib import Path

    from dev_org.model.board.board import BoardIssue


@dataclass(frozen=True)
class AttemptParts:
    """The attempt functions loop control runs, handed in by its caller (issue #2493).

    ``load`` reads the stored attempts of a state folder, by issue number.
    ``look`` runs one seamed look with the board folder, the GitHub folder and
    the engine script it is given. The service builds both from the attempts
    module, so loop control knows only this shape (ADR-DEV-012).
    """

    load: Callable[[Path], dict[str, Any]]
    look: Callable[[argparse.Namespace, str, str, str], int]
    #: The live engine processes dev-org owns, read by the restart and update checks.
    engine_processes: Callable[[], list[Any]]
    #: Builds the delivery-work measure of a repository for the board loop.
    measure_delivery: Callable[[str], Any]
    #: Builds the board loop one default look runs, so loop control never imports it (issue #5088).
    make_loop: Callable[..., Any]
    #: Builds the reader of a repository's stuck pull requests for that loop (issue #4808).
    stuck_prs: Callable[[str], Callable[[], list[Any]]]
    #: Reads a repository's open issues from the board, so loop control never imports the board wiring.
    fetch: Callable[[str], list[BoardIssue]]
    #: Creates the BOARD-R9 labels a repository lacks, before the first look (issue #6501).
    ensure_labels: Callable[[str], object]


# -- the GEN-R44 seams: one look with the board folder, the scripted engine,
# -- the GitHub folder and the clock (CLI-R39, BOARD-R27)


def other_generation_runs(attempts: AttemptParts) -> bool:
    """Whether a start must refuse because another generation works the board, said when so.

    Two loops never work the same board (GEN-R36). A start refuses while the
    one loop lock, shared by every generation (DEL-R28), names a live loop of
    another generation, or an attempt of it still runs. The caller exits with
    code 1, as refusals do (GEN-E8).
    """
    refusal = _loop_lock.refuse(
        generations.program_version(),
        attempts_running=_attempts_running_line(attempts.load),
    )
    if refusal is None:
        return False
    _refuse_start(refusal)
    return True


def _refuse_start(locked: _loop_lock.Refusal) -> None:
    """Print a GEN-R36 refusal in GEN-E8's shape.

    ``locked`` is the :class:`~dev_org.core.board.loop.loop_lock.Refusal` naming the
    generation that stands in the way. The message names that generation and,
    when a delivery is known to be in flight, the attempt.
    """
    print(f"error: generation {locked.generation} still has a delivery running")  # noqa: T201
    if locked.running:
        print(f"  why:  {locked.running}; two loops never work the same board")  # noqa: T201
    else:
        print(  # noqa: T201
            "  why:  a live loop of generation "
            f"{locked.generation} runs the board; two loops never work the same board"
        )
    print("  next: dev-org status")  # noqa: T201


def _attempts_running_line(load: Callable[[Path], dict[str, Any]]) -> Callable[[], str | None]:
    """A line naming a delivery still in flight in the shared state folder, or None.

    ``dev-org start`` reads the same ``attempts.json`` the seamed loop keeps in
    the state folder of DEL-R28 (GEN-R37). A delivery that is not ``done`` is
    still running; its line feeds the GEN-R36 refusal's ``why`` (GEN-E8) and
    names the attempt another generation's loop is on. ``load`` is the
    caller's reader of the stored attempts.
    """
    attempts = load(forms.state_dir())

    def running() -> str | None:
        for number in sorted(attempts, key=lambda n: int(n) if str(n).isdigit() else 0):
            state = attempts[number]
            if state.get("phase") == "done":
                continue
            attempt = state.get("attempt") or 1
            since = state.get("started_at") or "unknown"
            title = state.get("title") or ""
            return f"#{number}, attempt {attempt}, since {since}{f' ({title})' if title else ''}"
        return None

    return running


def start_once(
    args: argparse.Namespace,
    attempts: AttemptParts,
    start_pause: Callable[[], str | None],
    deliver_run: Callable[..., int],
) -> int:
    """``dev-org start --once``: one look at the board, then stop (CLI-R39).

    ``attempts`` reads the stored attempts, runs the seamed look, and builds
    the default look's board loop; ``start_pause`` cleans up dead attempts' scratch and says
    why the loop must pause instead of starting, or None; ``deliver_run`` is
    the delivery run the caller hands in (issue #4869).

    With the seams of GEN-R44 set — ``DEVORG_BOARD_DIR``, ``DEVORG_ENGINE_SCRIPT``
    and ``DEVORG_GITHUB_DIR`` — the look reads the board folder, plays every
    scripted step due by the clock's time (``DEVORG_CLOCK``), finishes, merges
    and cleans up what the clock allows, and exits; the next call with a
    later clock goes on from the state it left. Without the seams the real
    board and the real engine remain the default, and the look is one pass
    of the loop ``work`` runs.
    """
    if getattr(args, "dry_run", False):
        print("dev-org start: dry run — the loop would look once at the board and stop.")  # noqa: T201
        return 0
    if other_generation_runs(attempts):
        return 1
    board_dir = os.environ.get(BOARD_DIR_ENV, "").strip()
    if not board_dir:
        return _start_once_default(args, start_pause, deliver_run, attempts)
    script = os.environ.get(SCRIPT_ENV, "").strip()
    github_dir = os.environ.get(GITHUB_DIR_ENV, "").strip()
    missing = [name for name, value in ((SCRIPT_ENV, script), (GITHUB_DIR_ENV, github_dir)) if not value]
    if missing:
        named = ", ".join(missing)
        message = "dev-org start: the board folder seam also needs the engine and GitHub seams; "
        message += f"missing: {named}"
        print(message)  # noqa: T201
        return 1
    return attempts.look(args, board_dir, github_dir, script)


def _start_once_default(
    args: argparse.Namespace,
    start_pause: Callable[[], str | None],
    deliver_run: Callable[..., int],
    attempts: AttemptParts,
) -> int:
    """One look with the real board and the real engine: the default (GEN-R44).

    The seams exist so a test can stand in for the outside world; with no
    seam set, the look is the same one pass ``work`` runs: fetch the open
    issues from the real board, choose, and deliver with the real engine.
    The caller hands in the run, and ``attempts`` builds the board loop, its
    delivery-work measure and its reader of stuck pull requests.
    """
    print("dev-org start: the loop looked once and stopped")  # noqa: T201

    # At start the loop removes scratch a dead attempt left, and pauses instead
    # of starting when the work folder's disk or /tmp is too full (t-GH-823
    # AC2/AC3), so a full mount never spends a delivery budget.
    pause = start_pause()
    if pause is not None:
        print(f"dev-org start: {pause}")  # noqa: T201
        return 1
    # The loop knows exactly BOARD-R9's labels and creates a missing one with
    # its description; an existing one and the area: family are left alone.
    attempts.ensure_labels(args.repo)

    def deliver(issue: BoardIssue) -> object:
        # The loop's ``loop.delivered`` names the pull request when one was
        # opened (t-GH-851 AC3): return the runner's result so the loop reads
        # the PR off it, while ``_run_delivery`` keeps its exit-code contract.
        holder: list[object] = []

        def _capture(result: dict[str, object]) -> None:
            holder.append(result)

        code = deliver_run(args, external_id=f"GH-{issue.external_id}", _delivered=_capture)
        return holder[0] if holder else code

    # The number of deliveries that run at once is a ``[limits]`` setting
    # (DEL-R11); an explicit ``--max-concurrent`` overrides it, and a bad
    # settings file stops the look before it starts anything (AC2).
    try:
        start_limits = _load_limits()
    except LimitsError as error:
        print(f"dev-org start: {error}")  # noqa: T201
        return 1
    concurrent = (
        int(args.max_concurrent)
        if getattr(args, "max_concurrent", None) is not None
        else start_limits.running_at_once
    )
    sink = loop_events.loop_event_sink()
    loop = attempts.make_loop(
        fetch=lambda: attempts.fetch(args.repo),
        deliver=deliver,
        on_event=sink,
        max_concurrent=concurrent,
        measure_delivery=attempts.measure_delivery(args.repo),
    )
    loop.stuck_prs = attempts.stuck_prs(args.repo)  # at the limit, mend one (issue #4808)
    if _look_once(loop, sink) is None:
        print("dev-org start: no clear eligible issue to deliver right now.")  # noqa: T201
    return 0


#: Who asks one look's loop to stop: the operator, with this command (LOG-R26).
ONCE_ASKER: dict[str, object] = {"asker": "operator", "by": "dev-org start --once"}


class _OneLook(Protocol):
    """The part of the board loop one look runs."""

    def run_once(self) -> object:
        """Fetch, choose, and deliver one issue to its end; the issue, or None."""
        ...


def _look_once(loop: _OneLook, emit: Callable[[str, dict[str, object]], None]) -> object:
    """One look between ``loop.started`` and ``loop.stopped``; returns the issue it chose, or None.

    The look runs a delivery it starts to its end (its pull request opened)
    before it returns, so the stop after it never cuts an attempt (DEL-R19).
    """
    emit("loop.started", {"started_by": "dev-org", "pid": os.getpid()})
    began = time.monotonic()
    try:
        return loop.run_once()
    finally:
        emit(
            "loop.stopped",
            {
                "reason": "one look",
                "ran_s": int(time.monotonic() - began),
                "last_event_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "runs_on": [],
                "pid": os.getpid(),
                "requested_by": ONCE_ASKER,
            },
        )


# -- the loop's switches: start, stop, one look, and one issue's stop
def live_session_count(load: Callable[[Path], dict[str, Any]], processes: Callable[[], list[Any]]) -> int:
    """How many engine sessions dev-org itself runs right now.

    ``load`` is the caller's reader of the stored attempts.

    A session is live when dev-org owns an ``opencode acp`` process (one it
    put its owner mark on), or the durable trace still records an open engine
    session, or the shared attempts folder names a delivery that is not done.
    Any one of the three means an engine is mid-delivery, so an upgrade must
    wait. The operator's own interactive OpenCode session carries no owner
    mark, so it is never counted (2026-12-08 decision).
    """
    count = 0
    with contextlib.suppress(Exception):  # an unreadable process table is no session
        count += len(processes())
    with contextlib.suppress(Exception):  # an unreadable trace is no live session
        session = live_engine_session_from_trace(settings.CONFIG_DIR / "follow.jsonl")
        if session is not None:
            count += 1
    with contextlib.suppress(Exception):  # an unreadable attempts folder is no session
        running = _attempts_running_line(load)()
        if running is not None:
            count += 1
    return count


def _live_drain_detail(load: Callable[[Path], dict[str, Any]], engine: Callable[[], list[Any]]) -> str:
    """What keeps dev-org from a clean drain, as a ``not yet`` line, or ``""``.

    The safe moment is: no dev-org-owned ``opencode acp``/``serve`` engine
    process and no live delivery in the shared attempts or the follow trace —
    the same three sources ``live_session_count`` counts, so the wait and the
    count can never disagree. A stale ``devorg-`` tmux view is never live: a
    finished delivery leaves its view behind (TMUX-R8) and the next
    reconciliation removes it, so an empty process/attempt/trace means the
    drain is clean even while the view lingers. The line names the delivery
    and how old it is, for the ``not yet — <delivery> is running (attempt
    <id>, <age>)`` report. ``dev-org update`` puts the same line in its
    refusal, and an attempt no source can name is called unknown.
    """
    with contextlib.suppress(Exception):  # an unreadable trace is no detail
        session = live_engine_session_from_trace(settings.CONFIG_DIR / "follow.jsonl")
        if session is not None:
            task = str(session.get("task_id") or "?")
            attempt = str(session.get("attempt_id") or "unknown")
            age = _restart.age_s(session.get("started_epoch"))
            return f"{task} is running (attempt {attempt}, {age})"
    with contextlib.suppress(Exception):  # an unreadable attempts folder is no detail
        running = _attempts_running_line(load)()
        if running is not None:
            return f"{running} still runs"
    with contextlib.suppress(Exception):  # an unreadable process table is no detail
        processes = engine()
        if processes:
            word = "process" if len(processes) == 1 else "processes"
            return f"{len(processes)} engine {word} still live (attempt unknown)"
    return ""


def update_engine(args: argparse.Namespace, attempts: AttemptParts) -> int:
    """``dev-org update``, with this module's live checks handed in."""
    return _restart.update_engine(
        args,
        live_count=lambda: live_session_count(attempts.load, attempts.engine_processes),
        live_detail=lambda: _live_drain_detail(attempts.load, attempts.engine_processes),
    )


def restart(args: argparse.Namespace, attempts: AttemptParts) -> int:
    """``dev-org restart``, with this module's live checks handed in."""
    return _restart.restart(
        args,
        live_count=lambda: live_session_count(attempts.load, attempts.engine_processes),
        live_detail=lambda: _live_drain_detail(attempts.load, attempts.engine_processes),
    )


__all__ = [
    "AttemptParts",
    "live_session_count",
    "other_generation_runs",
    "restart",
    "start_once",
    "update_engine",
]
