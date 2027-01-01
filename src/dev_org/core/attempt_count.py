"""How failed attempts on one issue are counted (DEL-R14).

An attempt that ends ``FAILED`` counts towards the limit of three; an
attempt the operator stopped (``stopped_by_operator``) is not a failure and
is never counted. Before each retry the loop writes one line that says
which attempt follows and how many of the three have failed, so the log
reads ``attempt 2 follows, 1 of 3 failed``.
"""

from __future__ import annotations

import pathlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: The failed attempts in a row after which a kept draft is closed and the operator is asked.
#: It lives here, the leaf rule that counts, so the board loop and the draft end read one
#: number without the loop importing the merge side (issue #6434).
FAILURE_LIMIT = 3
#: The reason an attempt ends with when the operator stopped it; a stop is not a failure.
STOP_REASON = "stopped_by_operator"
#: How an ending reason starts when the attempt was stopped, as a provider refusal is (DEL-R20).
STOPPED_PREFIX = "stopped: "

#: The end reasons that are not failures: the attempt was stopped on purpose.
UNCOUNTED_REASONS = frozenset({STOP_REASON, "stopped"})


def counts_as_failure(reason: str | None) -> bool:
    """Whether an attempt that ended for ``reason`` adds to the failure count."""
    if reason is not None and reason.startswith(STOPPED_PREFIX):
        return False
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


# The ledger (issue #1139): one small file per issue holds the failed attempts
# since its last success, so every attempt on the issue, in any run, reads the
# same number. ``loop.picked``, ``pr.opened`` and ``delivery.ended`` all name
# ``attempt_number``, and the three-failures close of issue #1108 reads it too.


def ledger_dir(git: Callable[..., str]) -> pathlib.Path:
    """The ledger folder, beside the repository's own git data like the draft streak."""
    common = pathlib.Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").strip())
    return common / "dev-org-retry"


def _ledger_file(folder: pathlib.Path, issue: str) -> pathlib.Path:
    return folder / f"issue-{issue.replace('/', '__')}.attempts"


def failed_since_success(folder: pathlib.Path, issue: str) -> int:
    """The failed attempts on ``issue`` since its last success, or none."""
    try:
        return max(int(_ledger_file(folder, issue).read_text().strip()), 0)
    except OSError, ValueError:
        return 0


def attempt_number(folder: pathlib.Path, issue: str) -> int:
    """The number of the attempt about to start: every failure since success, plus one."""
    return failed_since_success(folder, issue) + 1


def record_end(folder: pathlib.Path, issue: str, *, failed: bool) -> int:
    """Count one ended attempt; a success starts the count again. Returns the failures."""
    count = failed_since_success(folder, issue) + 1 if failed else 0
    path = _ledger_file(folder, issue)
    try:
        if count:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{count}\n")
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass  # a ledger that cannot be written never changes the delivery
    return count


def forgive_one(folder: pathlib.Path, issue: str) -> int:
    """Take one counted failure off ``issue``, as for broken local checks (issue #4791).

    Returns the failures left. Writing the count left is ``allow_attempts``
    with one more attempt than the issue has now.
    """
    left = max(failed_since_success(folder, issue) - 1, 0)
    allow_attempts(folder, issue, FAILURE_LIMIT - left)
    return left


def allow_attempts(folder: pathlib.Path, issue: str, allowed: int) -> None:
    """Leave ``allowed`` attempts before the next stop, so the groomer's last round is one (issue #4496).

    The stop comes when the count reaches a multiple of the limit, so the
    count is set that many failures short of it.
    """
    count = max(FAILURE_LIMIT - allowed, 0)
    path = _ledger_file(folder, issue)
    try:
        if count:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{count}\n")
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass  # a ledger that cannot be written leaves the usual three attempts


__all__ = [
    "UNCOUNTED_REASONS",
    "allow_attempts",
    "attempt_number",
    "counts_as_failure",
    "failed_since_success",
    "failures_after",
    "follow_line",
    "forgive_one",
    "ledger_dir",
    "limit_reached",
    "record_end",
]
