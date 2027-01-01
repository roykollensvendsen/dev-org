"""An end dev-org made itself is no failed model call, in either report (issue #2866)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dev_org.core.delivery.failures.engine_error import engine_error_record
from dev_org.core.observe.flow.flow.model_calls import failed_calls
from dev_org.model.results.model_failures import ModelCalls, model_call_counts

NOW = datetime(2026, 12, 22, 6, 0, tzinfo=UTC)
GLM, FLASH = "engy/glm-5.2", "engy/deepseek-v4-flash"
LIMITED = "the engine session failed: Error code: 429 - too many requests"
NO_CHANGE = "engine made no change; nothing opened"


def _error(error: str, *, attempt: str = "a-1", model: str = GLM, gave_up: bool = True) -> dict[str, object]:
    """The record a delivery writes for this error, one hour before NOW."""
    envelope = {"attempt_id": attempt, "occurred_at": (NOW - timedelta(hours=1)).isoformat()}
    return engine_error_record(
        RuntimeError(error), model=model, provider="engy", envelope=envelope, gave_up=gave_up
    )


def _counts(*records: dict[str, object]) -> list[ModelCalls]:
    return model_call_counts(list(records), since=NOW - timedelta(hours=12), until=NOW)


@pytest.mark.parametrize(
    "error",
    [
        "refused: a delivery must not read a credential file (.env)",
        NO_CHANGE,
        "uncommitted work remains but no engine-named file could be staged; nothing committed",
    ],
)
def test_an_own_ending_adds_no_failure_but_lists_its_model(error: str) -> None:
    """AC1: the model ran, so it is listed, and none of its calls failed."""
    assert _counts(_error(error)) == [ModelCalls(GLM, failures=0, retries=0)]


def test_a_rejected_call_counts_one_failure_retried_or_not() -> None:
    """AC2: a rate limit is the provider's failure, whatever dev-org did next."""
    one_failure = [ModelCalls(GLM, failures=1, retries=0)]
    assert _counts(_error(LIMITED, gave_up=False)) == one_failure
    assert _counts(_error(LIMITED, gave_up=True)) == one_failure


def test_both_reports_leave_out_the_same_record() -> None:
    """AC3: the morning count and the merge-rate diagnosis agree about one night."""
    records = [_error(NO_CHANGE, attempt="a-1"), _error(LIMITED, attempt="a-2", model=FLASH)]
    assert _counts(*records) == [ModelCalls(FLASH, failures=1), ModelCalls(GLM, failures=0)]
    assert set(failed_calls(records)) == {"a-2"}
