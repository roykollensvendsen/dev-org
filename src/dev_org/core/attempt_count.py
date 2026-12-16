"""How many of an issue's attempts failed, and when dev-org asks (DEL-R14).

Every failed end of an attempt counts against its issue; after three
``FAILED`` ends dev-org starts no further attempt and asks the operator.
An end the operator chose (``dev-org stop <issue>``) is ``stopped``, not
failed, and is never counted. ``dev-org deliver <issue>`` counts from 0
again, which is the caller dropping its count.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The failed ends after which dev-org asks the operator instead of trying again.
FAILURE_LIMIT = 3

#: The reasons an attempt ended as ``stopped`` rather than ``FAILED``.
STOPPED_REASONS = frozenset({"stopped_by_operator"})


def is_counted(reason: str | None) -> bool:
    """Whether an end with this reason counts as a failure (DEL-R14)."""
    return reason not in STOPPED_REASONS


def failures_after(prior: int, reason: str | None) -> int:
    """The failure count once an attempt has ended for ``reason``."""
    return prior + 1 if is_counted(reason) else prior


def must_ask(failures: int) -> bool:
    """Whether the count has reached the limit, so no further attempt starts."""
    return failures >= FAILURE_LIMIT


def follows_line(failures: int) -> str:
    """The log's line before the next attempt: ``attempt 2 follows, 1 of 3 failed``."""
    return f"attempt {failures + 1} follows, {failures} of {FAILURE_LIMIT} failed"


def pick_counts(failed: Mapping[str, int], external_id: str) -> dict[str, int]:
    """The counts an attempt's pick records, so the log can name them."""
    failures = failed.get(external_id, 0)
    return {"attempt": failures + 1, "failures": failures, "of": FAILURE_LIMIT}
