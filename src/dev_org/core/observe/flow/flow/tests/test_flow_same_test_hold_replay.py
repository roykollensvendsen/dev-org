"""The same-test hold replayed on the trace of PR #4090 on 25.12, when it never fired (issue #4403)."""

from __future__ import annotations

from dev_org.core.delivery.failures.failure_diagnosis import DIAGNOSED, FailureDiagnosis
from dev_org.core.merge.ci.ci_handback import failure_messages
from dev_org.core.observe.flow.flow.same_test_hold import HELD_EVENT, RULE, HoldSameTest, same_test_runs

#: The test PR #4090 failed in CI again and again on 25.12.
TEST = "src/dev_org/entries/tui/tests/test_tui_owns_its_folder.py::test_the_views_own_tests_run_alone_in_under_a_minute"
LEAD_IN = "src/dev_org/entries/tui/tests/test_stats_rate_lead_in.py::test_the_lead_in_never_shows_as_hours_of_the_window"

#: The summary lines of the CI log of run 51738296004, as GitHub gave them.
LOG = (
    "2026-12-25T06:26:55.5089891Z FAILED " + TEST + " - AssertionError: yPatch\n"
    "2026-12-25T06:26:55.5089891Z FAILED " + LEAD_IN + " - ValueError: min() iterable argument is empty\n"
)

Record = dict[str, object]
Events = list[tuple[str, dict[str, object]]]


def _red(head: str, tests: list[str], messages: dict[str, str] | None = None) -> Record:
    """One ``ci.failed_again`` as the loop wrote it for PR #4090."""
    payload: dict[str, object] = {"pr": "4090", "check": "checks (3.14)", "head_sha": head, "tests": tests}
    if messages is not None:
        payload["messages"] = messages
    return {"event_type": "ci.failed_again", "payload": payload}


def _handback() -> Record:
    return {"event_type": "ci.handback", "payload": {"external_id": "4084", "pr": "4090"}}


def _rework_ended(n: int) -> Record:
    """The rework's end: its own checks green, its pull request ready for CI."""
    payload = {"issue": "GH-4084", "pr": "4090", "pr_opened": True, "draft": False, "step": "opened"}
    return {"event_type": "delivery.ended", "attempt_id": f"a-t-GH-4084-{n}", "payload": payload}


def _day(tests: list[str], messages: dict[str, str] | None = None) -> list[Record]:
    """Three red CI runs, each followed by its hand-back and the rework that ended green locally."""
    records: list[Record] = []
    for n, head in enumerate(("2014724a", "14af1a4d", "3dec06c8")):
        records += [_red(head, tests, messages), _handback(), _rework_ended(n)]
    return records


def _watch(records: list[Record], events: Events) -> HoldSameTest:
    return HoldSameTest(
        read=lambda: list(records),
        hold=lambda _issue, _comment: None,
        emit=lambda kind, payload: events.append((kind, payload)),
    )


def test_three_red_runs_of_pr_4090_each_followed_by_its_handback_hold_issue_4084() -> None:
    events: Events = []
    assert _watch(_day([TEST, LEAD_IN]), events).step() == ["4084"]
    assert [p["rule"] for kind, p in events if kind == "flow.relieved"] == [RULE]
    (run,) = same_test_runs(_day([TEST, LEAD_IN]))
    assert {TEST, LEAD_IN} >= {run.test}
    assert [a.head for a in run.attempts] == ["2014724a", "14af1a4d", "3dec06c8"]


def test_red_runs_that_name_no_test_as_before_issue_4103_hold_nothing() -> None:
    assert same_test_runs(_day([])) == []


def test_a_draft_end_whose_checks_named_no_test_still_breaks_the_run() -> None:
    draft = {"issue": "GH-4084", "pr": "4090", "pr_opened": True, "draft": True, "failing_tests": []}
    records = _day([TEST])
    records.insert(6, {"event_type": "delivery.ended", "attempt_id": "a-draft", "payload": draft})
    assert same_test_runs(records) == []


class _Engine:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def diagnose(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return 'DIAGNOSIS: {"result": "issue", "ref": "4500", "cause": "the views test runs too long"}'


def test_a_held_issue_goes_to_the_failure_diagnosis_with_the_test_and_its_message() -> None:
    engine, journal = _Engine(), []
    diagnosis = FailureDiagnosis(engine, lambda kind, payload: journal.append((kind, payload)))
    sink = diagnosis.watching(lambda kind, payload: journal.append((kind, payload)), lambda: "2026-12-25")
    records = _day([TEST], failure_messages(LOG))
    watch = HoldSameTest(read=lambda: records, hold=lambda _issue, _comment: None, emit=sink)
    assert watch.step() == ["4084"]
    held = next(payload for kind, payload in journal if kind == HELD_EVENT)
    assert held["test"] == TEST
    assert held["message"] == "AssertionError: yPatch"
    (prompt,) = engine.prompts
    assert "issue:4084" in prompt
    assert TEST in prompt
    assert "AssertionError: yPatch" in prompt
    assert [kind for kind, _ in journal].count(DIAGNOSED) == 1
