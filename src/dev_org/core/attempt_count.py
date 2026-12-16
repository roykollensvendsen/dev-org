"""How failed attempts are counted against one issue (DEL-R14).

An issue may fail three times before dev-org starts no further attempt and
asks the operator. A ``stopped`` end, where the operator ended the attempt
(DEL-R45), is not a failure and is never counted. Each counted failure that
leaves room for another attempt writes one line such as
``attempt 2 follows, 1 of 3 failed``, so the log tells a retry from a new
start. ``dev-org deliver <issue>`` starts the count from 0 again.
"""

from __future__ import annotations

#: How many ``FAILED`` ends one issue may have before dev-org stops trying it
#: and asks the operator (DEL-R14).
FAILED_LIMIT = 3

#: The end reasons that are not failures and never count under DEL-R14.
NOT_COUNTED_REASONS = frozenset({"stopped_by_operator"})


def counts_as_failure(reason: str | None) -> bool:
    """Whether an end with ``reason`` counts toward :data:`FAILED_LIMIT`."""
    return reason not in NOT_COUNTED_REASONS


def follows_line(failed: int) -> str:
    """The log line after ``failed`` counted failures, while another attempt follows."""
    return f"attempt {failed + 1} follows, {failed} of {FAILED_LIMIT} failed"


__all__ = ["FAILED_LIMIT", "NOT_COUNTED_REASONS", "counts_as_failure", "follows_line"]
