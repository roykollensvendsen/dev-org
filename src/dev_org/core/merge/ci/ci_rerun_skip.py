"""When the rerun before a CI hand-back is pointless, so the red run goes straight back (issue #2283).

The loop asks GitHub to rerun a red run's failed jobs once before it hands the
run back to the engine (issue #1383). Two cases make that rerun useless. The
GitHub App may lack ``actions: write``, and then GitHub refuses every rerun
with a plain 403; from 19 December that refusal was read as the burst limit
and the red run was never handed back. And a test the delivery already saw
fail in its own local checks will not pass on a rerun either.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.model.results.burst_limit import burst_wait, refused

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.model.results.red_runs import RedRun

#: The events written when the rerun is refused, and when it is skipped.
RERUN_REFUSED_EVENT = "ci.rerun_refused"
RERUN_SKIPPED_EVENT = "ci.rerun_skipped"


def permission_refused(error: BaseException) -> bool:
    """Whether GitHub refused with a 403 or 429 that carries none of the burst limit's signs."""
    return refused(error) and burst_wait(error) is None


def already_failed_locally(tests: Iterable[str], local: Iterable[str]) -> bool:
    """Whether every failing test of the red run also failed in the delivery's own checks."""
    named = set(tests)
    return bool(named) and named.issubset(set(local))


def local_failures_on(
    records: Callable[[], Iterable[Mapping[str, object]]],
) -> Callable[[RedRun], frozenset[str]]:
    """The tests the last ``delivery.ended`` of a red run's PR named failing, read from the trace."""

    def local(red: RedRun) -> frozenset[str]:
        found: frozenset[str] = frozenset()
        for record in records():
            failing = _ended_failing(record, red.pr)
            if failing is not None:
                found = failing
        return found

    return local


def _ended_failing(record: Mapping[str, object], pr: str) -> frozenset[str] | None:
    """The failing tests one trace record names for ``pr``, or None when it is not its ending."""
    if record.get("event_type") != "delivery.ended":
        return None
    raw = record.get("payload")
    payload: Mapping[str, object] = raw if isinstance(raw, dict) else {}
    if str(payload.get("pr")) != pr:
        return None
    failing = payload.get("failing_tests")
    return frozenset(map(str, failing)) if isinstance(failing, list) else frozenset()
