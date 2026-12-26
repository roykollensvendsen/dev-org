"""Starting and guarding a delivery: the loop's start-up and the delivery's refusals.

These steps used to live on the service, which made every module that imports
the service reach the whole delivery runner (issue #4846). They have one job:
clean up and check the disk before the loop starts, refuse a delivery outside
the mandate or with a refusal the operator can act on, and give the run the
clone address and the checks' last measured time.
"""

from __future__ import annotations

import functools
import os
import sys
from datetime import UTC, datetime
from typing import TYPE_CHECKING, NoReturn

from dev_org import cli_errors
from dev_org.core.delivery import DeliveryError, DeliveryRefusedError, clean_scratch, scratch_pause_reason
from dev_org.core.delivery.checks import last_check_time_from
from dev_org.core.delivery.workspace import sweep_attempt_tmp
from dev_org.profile import mandate_refusal
from dev_org.settings import scratch_dir as _scratch_dir
from dev_org.sinks import loop_journal as _loop_journal

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

#: How much of the trace's end is read for the checks' last measured time: the
#: trace grows to many megabytes, and the newest record is near its end.
_CHECK_TIME_TAIL_BYTES = 8 * 1024 * 1024


def last_check_time(trace: pathlib.Path) -> int | None:
    """The local checks' last measured time from the end of the trace, or None (t-GH-931).

    None (nothing measured, or an unreadable trace) makes the runner keep its
    ten-minute fallback for the checks.
    """
    try:
        with trace.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - _CHECK_TIME_TAIL_BYTES))
            tail = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    return last_check_time_from(tail.splitlines())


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
