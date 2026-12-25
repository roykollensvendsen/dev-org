"""The same-test hold fires on the trace that PR #4090 left on 25.12 (issue #4403).

On 25.12 the hold never fired. Two things in the order the loop writes the
trace hid the run: each ``ci.failed_again`` comes just before the
``ci.handback`` that ties its pull request to the issue, and each rework the
hand-back starts ends with a ``delivery.ended`` naming no failing test,
because its local checks passed before CI failed the same test again.
"""

from __future__ import annotations

from dev_org.core.flow.same_test_hold import HoldSameTest, same_test_runs

#: The test PR #4090 failed in six CI runs on 25.12.
TEST = "tests/test_tui_owns_its_folder.py::test_the_views_own_tests_run_alone_in_under_a_minute"

Record = dict[str, object]


def _ended(n: int) -> Record:
    """A rework of issue #4084 whose local checks passed: it names no failing test."""
    return {
        "event_type": "delivery.ended",
        "task_id": "t-GH-4084",
        "occurred_at": f"2026-12-25T1{n}:00:00+00:00",
        "attempt_id": f"a-t-GH-4084-{n}",
        "payload": {"issue": "GH-4084", "pr": "4090", "pr_opened": True},
    }


def _red(n: int) -> list[Record]:
    """One red CI run as the loop writes it: the failure first, then its hand-back."""
    failed: Record = {
        "event_type": "ci.failed_again",
        "task_id": "",
        "occurred_at": f"2026-12-25T1{n}:30:00+00:00",
        "payload": {
            "pr": "4090",
            "check": "checks (3.14)",
            "head_sha": f"{n}" * 40,
            "run_id": f"5150{n}",
            "attempt": "2",
            "tests": [TEST],
        },
    }
    handback: Record = {
        "event_type": "ci.handback",
        "task_id": "t-GH-4084",
        "occurred_at": f"2026-12-25T1{n}:30:01+00:00",
        "payload": {"external_id": "4084", "title": "The views own their tests", "pr": "4090"},
    }
    return [failed, handback]


def _trace_of_pr_4090(rounds: int = 3) -> list[Record]:
    records: list[Record] = []
    for n in range(rounds):
        records += [_ended(n), *_red(n)]
    return records


def test_the_trace_of_pr_4090_holds_issue_4084_after_three_red_runs_of_one_test() -> None:
    (run,) = same_test_runs(_trace_of_pr_4090())
    assert run.external_id == "4084"
    assert run.test == TEST
    assert [a.head[0] for a in run.attempts] == ["0", "1", "2"]
    assert same_test_runs(_trace_of_pr_4090(rounds=2)) == []

    held: list[str] = []
    events: list[tuple[str, dict[str, object]]] = []
    watch = HoldSameTest(
        read=_trace_of_pr_4090,
        hold=lambda issue, _comment: held.append(issue),
        emit=lambda kind, payload: events.append((kind, payload)),
    )
    assert watch.step() == ["4084"]
    assert held == ["4084"]
    assert "flow.relieved" in [kind for kind, _ in events]


def test_a_red_run_waits_for_the_hand_back_that_names_its_issue() -> None:
    reds = [record for n in range(3) for record in _red(n)]
    assert [run.external_id for run in same_test_runs(reds)] == ["4084"]
    unlinked = [record for record in reds if record["event_type"] == "ci.failed_again"]
    assert same_test_runs(unlinked) == []


def test_a_clean_end_that_no_red_run_follows_still_breaks_the_run() -> None:
    records = [*_trace_of_pr_4090(rounds=2), _ended(5), *_red(6)[1:]]
    assert same_test_runs(records) == []
