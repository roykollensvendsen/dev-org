"""A check that hit its own time limit is not read back as the suite's time (issue #5264).

On 27 December the local check ran into its 1800 s limit under load, and
1801 s was journaled as the whole suite's time. The next delivery kept that
much for its checks, its engine got one second, left an empty branch, and the
empty branch ran the whole suite again, which timed out again. 132 of 381
deliveries that day were cut like this.
"""

from __future__ import annotations

import json

from dev_org.core.delivery.steps.delivery.checks import CHECKS_MEASURED_EVENT, last_check_time_from

LIMIT_S = 1800


def _measured(seconds: int, *, timed_out: bool | None = None) -> str:
    payload: dict[str, object] = {"checks_time_s": seconds, "tests": [], "steps": []}
    if timed_out is not None:
        payload["timed_out"] = timed_out
    return json.dumps({"event_type": CHECKS_MEASURED_EVENT, "payload": payload})


def test_a_timed_out_check_does_not_replace_the_last_one_that_finished() -> None:
    lines = [_measured(420, timed_out=False), _measured(1801, timed_out=True)]

    assert last_check_time_from(lines, limit_s=LIMIT_S) == 420


def test_a_record_from_before_the_flag_is_known_by_reaching_the_limit() -> None:
    lines = [_measured(390), _measured(1801), _measured(1802)]

    assert last_check_time_from(lines, limit_s=LIMIT_S) == 390


def test_only_timed_out_checks_leave_the_runner_its_fallback() -> None:
    assert last_check_time_from([_measured(1801, timed_out=True)], limit_s=LIMIT_S) is None


def test_a_check_that_finished_under_the_limit_still_counts() -> None:
    lines = [_measured(420), _measured(1790, timed_out=False)]

    assert last_check_time_from(lines, limit_s=LIMIT_S) == 1790


def test_the_trace_of_27_december_gives_the_engine_its_time_back() -> None:
    """The real shape: finished checks, then a run of timeouts at the limit."""
    lines = [_measured(490)] + [_measured(s) for s in (1789 + 12, 1801, 1802, 1803)]

    assert last_check_time_from(lines, limit_s=LIMIT_S) == 490
    # Without the limit, as before this change, the timeout won and the engine got 1 s.
    assert last_check_time_from(lines) == 1803
