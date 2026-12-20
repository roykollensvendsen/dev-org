"""Nothing is retried until its last failure is understood (t-GH-1984)."""

from __future__ import annotations

from dev_org.core.failure_diagnosis import DIAGNOSED
from dev_org.core.retry_gate import WAITS_FOR_DIAGNOSIS, RetryGate


def _refused(reason: str) -> dict[str, object]:
    return {"event_type": "loop.refused", "payload": {"issue": 1550, "reason": reason}}


def _diagnosed(result: str, ref: str, cause: str) -> dict[str, object]:
    payload = {
        "step": "loop.refused",
        "subject": "issue:1550",
        "outcome": "tests failed",
        "state": "",
        "result": result,
        "ref": ref,
        "cause": cause,
    }
    return {"event_type": DIAGNOSED, "payload": payload}


def _never(_ref: str) -> bool:
    return False


def test_an_issue_that_never_failed_is_picked() -> None:
    assert RetryGate().waits("issue:1550", _never) is None


def test_an_undiagnosed_failure_holds_the_retry_and_names_why() -> None:
    gate = RetryGate([_refused("tests failed")])
    assert gate.waits("issue:1550", _never) == WAITS_FOR_DIAGNOSIS
    assert gate.waits("1550", _never) == WAITS_FOR_DIAGNOSIS


def test_a_passing_cause_is_retried_without_a_diagnosis() -> None:
    gate = RetryGate([_refused("GitHub answered 502 Bad Gateway")])
    assert gate.waits("issue:1550", _never) is None


def test_a_diagnosed_failure_filed_as_an_issue_may_be_retried() -> None:
    gate = RetryGate([_refused("tests failed"), _diagnosed("issue", "2001", "flaky clock")])
    assert gate.waits("issue:1550", _never) is None


def test_a_new_failure_needs_its_own_diagnosis() -> None:
    gate = RetryGate(
        [_refused("tests failed"), _diagnosed("issue", "2001", "clock"), _refused("lint failed")]
    )
    assert gate.waits("issue:1550", _never) == WAITS_FOR_DIAGNOSIS


def test_a_retry_waits_for_its_fix() -> None:
    gate = RetryGate([_refused("tests failed"), _diagnosed("pr", "#2002", "missing config")])
    merged: set[str] = set()

    def is_merged(ref: str) -> bool:
        return ref.lstrip("#") in merged

    assert gate.waits("issue:1550", is_merged) == "waits for the fix in PR #2002 to merge"
    merged.add("2002")
    assert gate.waits("issue:1550", is_merged) is None


def test_the_retry_brief_opens_with_the_cause_and_what_changed() -> None:
    gate = RetryGate([_refused("tests failed"), _diagnosed("pr", "2002", "missing config")])
    brief = gate.brief("issue:1550", "The last attempt failed: tests failed")
    cause_at = brief.index("missing config")
    assert brief.startswith("## The last failure's cause")
    assert cause_at < brief.index("PR #2002 has merged") < brief.index("The last attempt failed")


def test_a_brief_without_a_diagnosis_is_the_failure_text() -> None:
    assert RetryGate().brief("issue:1550", "failed") == "failed"
