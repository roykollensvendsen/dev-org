"""Starting and guarding a delivery: the loop's start-up and the delivery's refusals.

These steps used to live on the service, which made every module that imports
the service reach the whole delivery runner (issue #4846). They have one job:
clean up and check the disk before the loop starts, refuse a delivery outside
the mandate or with a refusal the operator can act on, and give the run the
clone address and the checks' last measured time.

The module is also the seams the engine run reads at call time (issue #4869):
it hands itself to ``run_delivery``, and each name the run reads is taken from
the module that defines it, never from the service.
"""

from __future__ import annotations

import functools
import os
import shlex
import sys
from datetime import UTC, datetime
from typing import TYPE_CHECKING, NoReturn

from dev_org.core.delivery.attempts import attempt_claim
from dev_org.core.delivery.attempts.delivery_upkeep.checkout import default_workspace
from dev_org.core.delivery.attempts.delivery_upkeep.scratch import clean_scratch, scratch_pause_reason
from dev_org.core.delivery.attempts.delivery_upkeep.sweep import (
    attempt_tmp_path,
    sweep_attempt_tmp,
    with_attempt_tmp,
)
from dev_org.core.delivery.steps.delivery import (
    DeliveryError,
    DeliveryRefusedError,
    DeliveryRunner,
    default_worktrees_root,
    ensure_delivery_workspace,
    make_policy,
)
from dev_org.core.delivery.steps.delivery.checks import last_check_time_from
from dev_org.core.delivery.steps.delivery.git_auth import PUSH_FAILED
from dev_org.core.delivery.steps.delivery.red_tests import red_tests_from
from dev_org.foundation.state import forms
from dev_org.foundation.state.trace_records.trace import iter_trace as _iter_trace
from dev_org.foundation.support.profile import mandate_refusal
from dev_org.model.results.check_extras import UV_RUN
from dev_org.service import settings
from dev_org.service.delivery import attempt_time as _attempt_time
from dev_org.service.delivery.attempts import run as _run
from dev_org.service.hosts import board_wiring as _board_wiring
from dev_org.service.journal.sinks import loop_journal as _loop_journal
from dev_org.service.loop import cli_errors
from dev_org.service.loop.tmux_view import apply_tmux_view, record_session_start
from dev_org.service.settings import load_limits as _load_limits
from dev_org.service.settings import scratch_dir as _scratch_dir

if TYPE_CHECKING:
    import argparse
    import pathlib
    from collections.abc import Callable, Sequence

#: The names only the engine run reads, through this module as its seams.
__all__ = [
    "PUSH_FAILED",
    "DeliveryRunner",
    "_load_limits",
    "apply_tmux_view",
    "attempt_tmp_path",
    "default_workspace",
    "default_worktrees_root",
    "ensure_delivery_workspace",
    "make_policy",
    "record_session_start",
]

#: How much of the trace's end is read for the checks' last measured time: the
#: trace grows to many megabytes, and the newest record is near its end.
_CHECK_TIME_TAIL_BYTES = 8 * 1024 * 1024


def last_check_time(trace: pathlib.Path, *, limit_s: int | None = None) -> int | None:
    """The local checks' last measured time from the end of the trace, or None (t-GH-931).

    None (nothing measured, or an unreadable trace) makes the runner keep its
    ten-minute fallback for the checks. A check that ran into ``limit_s``, the
    local checks' own time limit, is not a measure (issue #5264).
    """
    try:
        with trace.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - _CHECK_TIME_TAIL_BYTES))
            tail = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    return last_check_time_from(tail.splitlines(), limit_s=limit_s)


#: How much of the trace's end is read for a pull request's red CI run: a day's
#: trace passes 400 MB, and a redelivery comes within hours of the red run.
_RED_TESTS_TAIL_BYTES = 64 * 1024 * 1024


def red_tests(trace: pathlib.Path, pr: str) -> tuple[str, ...]:
    """The tests the newest red CI run of ``pr`` named in the trace's end; none when unread (issue #5501)."""
    try:
        with trace.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - _RED_TESTS_TAIL_BYTES))
            tail = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return ()
    return red_tests_from(tail.splitlines(), pr)


def refuse_delivery(labels: tuple[str, ...], refusal: object) -> NoReturn:
    """Raise a refused delivery so the caller carries its diagnosis onward.

    The three refusal classes an operator can act on (project settings, the
    model/provider, the engine key — t-GH-615) raise a
    :class:`DeliveryRefusedError` instead of printing and returning a bare exit
    code, so the loop journals the error/why/next on ``loop.failed`` and a
    one-shot command prints and journals them. ``labels`` names the refusal's
    fields (for the writer); ``refusal`` is the error to raise.
    """
    del labels  # the refusal's fields are its own dataclass, not a label list
    if isinstance(refusal, DeliveryRefusedError):
        raise refusal
    raise DeliveryError(str(refusal)) from None


def loop_startup_cleanup() -> None:
    """Remove dead attempts' scratch at loop start and say how much it freed.

    A scratch folder whose owner process is gone is removed (t-GH-823 AC2), as is
    every ``tmp/<attempt>`` no running attempt holds (``tmp.swept``, issue #1803);
    the freed bytes go to the follow trace. Best-effort like every trace write.
    """
    swept = sweep_attempt_tmp(
        lambda kind, data: _loop_journal.journal_trace_record({"event_type": kind, "payload": data})
    )
    freed = clean_scratch(_scratch_dir()) + swept[1]
    if freed <= 0:
        return
    _loop_journal.journal_trace_record(
        {
            "event_type": "loop.cleaned_scratch",
            "source": "dev-org-loop",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": {"freed_bytes": freed},
        }
    )


def loop_disk_pause_reason() -> str | None:
    """Why the loop should pause instead of starting a delivery, or None.

    t-GH-823 AC3: when the work folder's disk or /tmp has less than two
    gigabytes free, a delivery must not start — the engine starts and the
    checks write there.
    """
    return scratch_pause_reason(_scratch_dir())


def loop_start_pause() -> str | None:
    """Clean up dead attempts' scratch, then say why the loop must pause, or None."""
    loop_startup_cleanup()
    return loop_disk_pause_reason()


def delivery_clone_remote(repo: str) -> str:
    """The git URL the shared delivery checkout is cloned from (t-GH-848).

    It is one function so a test can point it at a local repository and never
    reach the network.
    """
    return f"https://github.com/{repo}.git"


def refused_exit(refusal: DeliveryRefusedError) -> int:
    """Print and journal one refused delivery; return the refusal exit code (1).

    The one-shot ``dev-org deliver`` prints ``error:``/``why:``/``next:`` to
    the operator's terminal and journals the same three fields to the follow
    trace (t-GH-615), so a later ``dev-org status`` sees the cause.
    """
    r = refusal.refusal
    sys.stdout.write(f"error: {r.error}\n  why:  {r.why}\n  next: {r.next}\n")
    _loop_journal.journal_loop_failed(refusal)
    return 1


def within_deliver_mandate[**P](run: Callable[P, int]) -> Callable[P, int]:
    """Refuse ``deliver`` outside the hub mandate, before the run writes anything (issue #211)."""

    @functools.wraps(run)
    def gated(*args: P.args, **kwargs: P.kwargs) -> int:
        refusal = mandate_refusal("deliver")
        if refusal is not None:
            raise cli_errors.not_allowed(refusal, next_step="dev-org --help")
        return run(*args, **kwargs)

    return gated


#: The local check a delivery runs before it opens its pull request; it
#: installs the same optional extras as continuous integration (issue #5846).
DELIVERY_VERIFY_COMMAND = f"{UV_RUN} dev-org check"

#: dev-org's lint gate, which a late delivery still runs (issue #5147); one
#: line per fault, so the draft's body names each rule and file.
DELIVERY_LINT_COMMAND = "uv run ruff check --output-format concise --quiet . && uv run ruff format --check ."


def changed_lint_commands(paths: Sequence[str]) -> tuple[str, ...]:
    """dev-org's lint gates over the changed Python files, run before the full checks (issue #6329)."""
    files = " ".join(shlex.quote(path) for path in paths if path.endswith(".py"))
    if not files:
        return ()
    return (f"uv run ruff check --output-format concise {files}", f"uv run ruff format --check {files}")


#: The board and gateway the run reads here (issue #3920); the board wiring builds both.
delivery_board = _board_wiring.delivery_board
delivery_gateway = _board_wiring.delivery_gateway
#: Who last added ``ready``, which the runner asks before its engine runs (issue #6594).
ready_author_reader = _board_wiring.ready_author_reader
CONFIG_DIR = settings.CONFIG_DIR
#: The time an issue's next attempt gets, read from the trace by the follow
#: package's reader (issue #5310): bound here, so the engine run needs neither.
issue_attempt_time = functools.partial(_attempt_time.for_issue, read=_iter_trace)


def _verb(args: argparse.Namespace) -> str:
    """The dispatch verb (deliver or work) for a diagnostic message."""
    return getattr(args, "command", "deliver") or "deliver"


def _issue_held_here(external_id: str) -> bool:
    """Whether a live attempt on this machine holds the issue's claim file (issue #4119)."""
    return attempt_claim.live_holder(forms.claims_dir(), external_id) is not None


def _durable_operation_journal() -> object:
    """The durable operations journal for deliveries, or the in-memory twin.

    Ownership and idempotency at the delivery entry are decided by a durable
    lease in the operations journal (issue #168). When PostgreSQL is
    unreachable the in-memory journal stands in: the delivery still runs, but
    its lease does not survive the process. Direct store reach is hub-only
    (issue #211): without believable hub credentials the journal is the
    in-memory twin, and a node's delivery never opens the operator's database.
    """
    return _board_wiring.durable_journal()


def durable_operation_journal() -> object:
    """The journal of :func:`_durable_operation_journal`, read at call time, for a command (issue #5403)."""
    return _durable_operation_journal()


# This module is the seams the engine run reads at call time (issues #2209,
# #4869): each name comes from the module that defines it, never the service.
_run_delivery = within_deliver_mandate(
    with_attempt_tmp(functools.partial(_run.run_delivery, sys.modules[__name__]))
)
_run_delivery_followed = functools.partial(_run.run_delivery_followed, sys.modules[__name__])


def deliver_issue(args: argparse.Namespace, **kwargs: object) -> int:
    """The delivery run the loop's one look is handed, read here at call time (issue #4869)."""
    return _run_delivery(args, **kwargs)
