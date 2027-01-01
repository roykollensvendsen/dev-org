"""A green PR that waits 20 minutes for a person under needs:human is a stall (issue #5704).

On 29 December PR #5642 fixed the red secret scan on main. It changed the
scan's settings, so it was labelled needs:human at 04.40 Oslo (03.40 UTC) and
waited, green, until 08.33 with no record of the wait. These tests run the
merge pass on a fake clock and read the trace the Needs you list reads.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.merge.steps.merge import MergePolicy, MergeService, PullRequest
from dev_org.core.merge.steps.merge.human_overdue import HUMAN_RULE
from dev_org.core.merge.steps.merge.tests.test_merge_gates import _pr, _StatusGateway
from dev_org.core.observe.views.views.needs import open_stalls

AT_0440_OSLO = datetime(2026, 12, 29, 3, 40, tzinfo=UTC)
TITLE = "fix: let the secret scan pass a line of Python it took for a key"
SUBJECT = f"PR #5642 {TITLE}"
GREEN: dict[str, object] = {"state": "clean", "failed_checks": []}
RUNNING: dict[str, object] = {"state": "blocked", "failed_checks": []}
RED: dict[str, object] = {"state": "blocked", "failed_checks": ["secret-scan"]}


class _Clocked(MergeService):
    """The merge service on the test's clock."""

    clock = AT_0440_OSLO

    def _now(self) -> datetime:
        return self.clock


def _held_5642(*, labelled: bool = True) -> PullRequest:
    """PR #5642 as the merge pass read it: own, green, held by the operator's label."""
    labels = frozenset({"needs:human"}) if labelled else frozenset()
    return _pr(number="5642", title=TITLE, labels=labels)


class _Replay:
    """One merge service and its trace, passed over PR lists at chosen minutes after 04.40."""

    def __init__(self, status: dict[str, object]) -> None:
        self.gateway = _StatusGateway({"5642": status})
        self.trace: list[dict[str, object]] = []
        self.service = _Clocked(
            gateway=self.gateway,  # type: ignore[arg-type]
            policy=MergePolicy(require_branch_protection=False),
            shadow_rounds=0,
            on_event=self._sink,
        )

    def _sink(self, event: str, payload: dict[str, object]) -> None:
        self.trace.append(
            {"event_type": event, "payload": payload, "occurred_at": self.service.clock.isoformat()}
        )

    def run(self, minutes: range | tuple[int, ...], prs: list[PullRequest]) -> None:
        for minute in minutes:
            self.service.clock = AT_0440_OSLO + timedelta(minutes=minute)
            self.service.run_once(prs)

    def records(self, event: str) -> list[dict[str, object]]:
        return [r["payload"] for r in self.trace if r["event_type"] == event]  # type: ignore[misc]

    def rows(self, minute: int) -> list[tuple[object, object]]:
        rows = open_stalls(self.trace, AT_0440_OSLO + timedelta(minutes=minute))
        return [(row["rule"], row["subject"]) for row in rows]


def test_the_replayed_pr_5642_has_its_stall_by_05_00() -> None:
    replay = _Replay(GREEN)
    replay.run(range(21), [_held_5642()])

    stalled = replay.records("flow.stalled")
    assert [(r["rule"], r["pr"], r["title"]) for r in stalled] == [(HUMAN_RULE, "5642", TITLE)]
    assert replay.rows(20) == [(HUMAN_RULE, SUBJECT)]


def test_a_green_held_pr_is_named_once_and_not_before_twenty_minutes() -> None:
    replay = _Replay(GREEN)
    replay.run(range(20), [_held_5642()])
    assert replay.records("flow.stalled") == []

    replay.run((20, 30, 60), [_held_5642()])
    assert len(replay.records("flow.stalled")) == 1


def test_the_row_goes_once_the_label_is_taken_off() -> None:
    replay = _Replay(GREEN)
    replay.run((0, 20), [_held_5642()])
    replay.run((21,), [_held_5642(labelled=False)])

    assert replay.records("flow.unstalled") == [{"rule": HUMAN_RULE, "subject": SUBJECT}]
    assert replay.rows(21) == []


def test_the_row_goes_once_the_pr_is_closed() -> None:
    replay = _Replay(GREEN)
    replay.run((0, 20), [_held_5642()])
    replay.run((21,), [])

    assert replay.records("flow.unstalled") == [{"rule": HUMAN_RULE, "subject": SUBJECT}]
    assert replay.rows(21) == []


def test_a_held_pr_with_red_checks_is_no_stall() -> None:
    replay = _Replay(RED)
    replay.run(range(0, 61, 5), [_held_5642()])

    assert [r for r in replay.records("flow.stalled") if r["rule"] == HUMAN_RULE] == []


def test_a_held_pr_with_checks_still_running_is_no_stall() -> None:
    replay = _Replay(RUNNING)
    replay.run(range(0, 61, 5), [_held_5642()])

    assert replay.records("flow.stalled") == []


def test_the_clock_starts_only_once_the_running_checks_turn_green() -> None:
    replay = _Replay(RUNNING)
    replay.run(range(15), [_held_5642()])
    replay.gateway.statuses["5642"] = GREEN
    replay.run(range(15, 35), [_held_5642()])
    assert replay.records("flow.stalled") == []

    replay.run((35,), [_held_5642()])
    assert len(replay.records("flow.stalled")) == 1


def test_a_pr_held_only_for_the_likeness_check_is_left_to_its_own_rule() -> None:
    replay = _Replay(GREEN)
    held = _pr(number="5642", title=TITLE, needs_human=True, likeness_wait=True, likeness_file="a.py")
    replay.run(range(0, 31, 5), [held])

    assert [r["rule"] for r in replay.records("flow.stalled")] == ["likeness-waits"]
