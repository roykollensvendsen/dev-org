"""How failed attempts on one issue are counted (DEL-R14).

An attempt that ends ``FAILED`` counts towards the limit of three; an
attempt the operator stopped (``stopped_by_operator``) is not a failure and
is never counted. Before each retry the loop writes one line that says
which attempt follows and how many of the three have failed, so the log
reads ``attempt 2 follows, 1 of 3 failed``.
"""

from __future__ import annotations

from dev_org.core.draft_end import FAILURE_LIMIT
from dev_org.core.step_ins import STOP_REASON

#: The end reasons that are not failures: the attempt was stopped on purpose.
UNCOUNTED_REASONS = frozenset({STOP_REASON, "stopped"})


def counts_as_failure(reason: str | None) -> bool:
    """Whether an attempt that ended for ``reason`` adds to the failure count."""
    return reason not in UNCOUNTED_REASONS


def failures_after(failed: int, reason: str | None) -> int:
    """The failure count after one more attempt ended for ``reason``."""
    return failed + 1 if counts_as_failure(reason) else failed


def limit_reached(failed: int) -> bool:
    """Whether the failures have reached the limit, so the operator is asked."""
    return failed >= FAILURE_LIMIT


def follow_line(failed: int) -> str:
    """The log line written before the next attempt starts."""
    return f"attempt {failed + 1} follows, {failed} of {FAILURE_LIMIT} failed"


__all__ = ["UNCOUNTED_REASONS", "counts_as_failure", "failures_after", "follow_line", "limit_reached"]
