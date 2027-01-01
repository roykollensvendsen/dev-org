"""A failed model call is named as its own cause of a merge-rate fall (issue #2665)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dev_org.core.delivery.failures.engine_error import engine_error_record
from dev_org.core.observe.flow.flow.diagnosis import Diagnosis, Finding, diagnose
from dev_org.core.observe.flow.flow.rate import DROPPED
from dev_org.core.observe.flow.flow.response import LESSON_TITLES, FlowResponse

NOW = datetime(2026, 12, 22, 3, 0, tzinfo=UTC)
SINCE = NOW - timedelta(hours=2)
GLM, FLASH = "engy/glm-5.2", "engy/deepseek-v4-flash"
LIMITED = "the engine session failed: Error code: 429 - too many requests"
INVALID = "the engine session failed: Error code: 400 - invalid request: empty message"


def _attempt(
    issue: int,
    error: str = "",
    *,
    model: str = GLM,
    minutes: float = 3,
    ready: bool = False,
) -> list[dict[str, object]]:
    """One attempt's trace, with the engine error the delivery itself would record."""
    start = SINCE + timedelta(minutes=10)
    end = start + timedelta(minutes=minutes)
    ids = {"task_id": f"t-GH-{issue}", "attempt_id": f"a-{issue}", "external_id": f"GH-{issue}"}
    reason = f"the engine could not deliver: {error}" if error else "Issue is only partly done"
    ended = {"step": "started", "reason": reason, "pr_opened": ready, "pr": "9" if ready else None}
    records: list[dict[str, object]] = [
        {"event_type": "session.started", **ids, "occurred_at": start.isoformat(), "payload": {}}
    ]
    if error:
        envelope = {**ids, "occurred_at": (end - timedelta(seconds=1)).isoformat()}
        records.append(
            engine_error_record(RuntimeError(error), model=model, provider="engy", envelope=envelope)
        )
    records.append({"event_type": "delivery.ended", **ids, "occurred_at": end.isoformat(), "payload": ended})
    return records


def _diagnose(*attempts: list[dict[str, object]]) -> Diagnosis:
    return diagnose([record for attempt in attempts for record in attempt], since=SINCE, until=NOW)


def _of_kind(diagnosis: Diagnosis, kind: str) -> list[Finding]:
    return [finding for finding in diagnosis.findings if finding.kind == kind]


def test_one_finding_per_model_and_failure_kind_with_its_evidence() -> None:
    """AC1: each model and kind of failure is one finding with attempts, count and words."""
    diagnosis = _diagnose(
        _attempt(1, LIMITED), _attempt(2, LIMITED), _attempt(3, INVALID), _attempt(4, LIMITED, model=FLASH)
    )
    found = {
        (f.evidence["model"], f.evidence["failure"]): (f.attempts, f.evidence["count"])
        for f in _of_kind(diagnosis, "model-calls-fail")
    }
    assert found == {
        (GLM, "rate_limited"): (("a-1", "a-2"), 2),
        (GLM, "invalid_request"): (("a-3",), 1),
        (FLASH, "rate_limited"): (("a-4",), 1),
    }
    heaviest = _of_kind(diagnosis, "model-calls-fail")[0]
    assert heaviest.evidence["provider_words"] == {"a-1": LIMITED, "a-2": LIMITED}
    assert heaviest.minutes == 6
    assert diagnosis.steps[0].note == "4 attempts ended, 4 on a failed model call"


def test_a_failed_call_is_not_also_an_early_stop() -> None:
    """AC2: only the early end without a failed call is still the engine stopping early."""
    diagnosis = _diagnose(_attempt(1, LIMITED), _attempt(2))
    assert [f.attempts for f in _of_kind(diagnosis, "engine-stops-early")] == [("a-2",)]
    assert [f.attempts for f in _of_kind(diagnosis, "model-calls-fail")] == [("a-1",)]


def test_a_call_that_did_not_end_the_attempt_is_no_cause() -> None:
    """A retried call, or one in an attempt that got its ready pull request, blames no model."""
    started, error, ended = _attempt(1, LIMITED)
    retried = [started, {**error, "payload": {**dict(error["payload"]), "gave_up": False}}, ended]  # type: ignore[call-overload]
    diagnosis = _diagnose(retried, _attempt(2, LIMITED, ready=True))
    assert [(f.kind, f.attempts) for f in diagnosis.findings] == [("engine-stops-early", ("a-1",))]


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        ("engine made no change; nothing opened", "engine-stops-early"),
        ("refused: a delivery must not read a credential file", "guard-ended-delivery"),
    ],
)
def test_an_end_dev_org_made_itself_is_no_failed_call(error: str, kind: str) -> None:
    """The trace of 16 December recorded these as engine errors; no provider rejected anything."""
    kinds = {finding.kind for finding in _diagnose(_attempt(1, error)).findings}
    assert kind in kinds
    assert "model-calls-fail" not in kinds


def test_a_refused_connection_is_the_only_cause_named() -> None:
    """A provider's "connection refused" is a failed call, not a guard refusal or lost time."""
    diagnosis = _diagnose(_attempt(1, "connection refused by the provider", minutes=21))
    assert [(f.kind, f.evidence["failure"]) for f in diagnosis.findings] == [
        ("model-calls-fail", "connection")
    ]


def test_a_call_that_failed_just_before_the_window_still_counts() -> None:
    """The issue diagnosis starts its window at the first end, after that attempt's error."""
    records = _attempt(1, LIMITED)
    ended = datetime.fromisoformat(str(records[-1]["occurred_at"]))
    diagnosis = diagnose(records, since=ended, until=NOW)
    assert [finding.kind for finding in diagnosis.findings] == ["model-calls-fail"]


class _Board:
    """A board double that keeps the issues it was asked to create."""

    def __init__(self) -> None:
        self.created: list[tuple[str, str]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del labels, milestone
        self.created.append((title, body))
        return "3000"

    def add_issue_comment(self, external_id: str, body: str) -> None:
        raise AssertionError(external_id + body)


def test_the_lesson_has_its_own_title_and_names_model_and_failure() -> None:
    """AC3: a merge-rate fall files a lesson of its own for the failing model."""
    board = _Board()
    records = [*_attempt(1, LIMITED), *_attempt(2, LIMITED)]
    response = FlowResponse(read=lambda: records, board=board, investigate=lambda _prompt: None)
    response.on_event(DROPPED, {}, NOW)
    ((title, body),) = board.created
    assert title == "Lesson: failed model calls end deliveries"
    assert list(LESSON_TITLES.values()).count(title) == 1
    assert f"failed model call: {GLM}, rate limited" in body
    assert LIMITED in body
    assert "Calls to the model named in the evidence" in body
