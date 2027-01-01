"""Issue #3534: a split answer that is not JSON shows its start in the trace.

On 23 December the engine's answer for one issue was "not JSON", and the
trace gave no hint of what the engine had said instead.
"""

from __future__ import annotations

from dev_org.core.plan.slices.split.tests.test_groom_proposer import CRITERIA_1824, run_idle_lane, seeded


def test_an_answer_that_is_not_json_logs_its_first_200_characters() -> None:
    board, seeded_issue = seeded(CRITERIA_1824)
    engine_answer = "I cannot split this issue, because " + "x" * 300
    events = run_idle_lane(board, seeded_issue, engine_answer)
    [error] = [data["error"] for kind, data in events if kind == "backlog.groom_failed"]
    assert "is not JSON" in str(error)
    assert repr(engine_answer[:200]) in str(error)
    assert engine_answer[:201] not in str(error)
