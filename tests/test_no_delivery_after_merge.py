"""A hand-back or retry opens no new PR once its issue's PR has merged (issue #1409)."""

from __future__ import annotations

import pytest

from dev_org.core.merge.ci.ci_handback import DONE_ELSEWHERE_EVENT, merged_pr, stop_after_merge


class _StoppedError(Exception):
    pass


class _Git:
    def __init__(self, pull_request: dict[str, object] | None) -> None:
        self.pull_request = pull_request
        self.opened: list[str] = []
        self.deleted: list[str] = []

    def pull_request_v1(self, _external_id: str) -> dict[str, object] | None:
        return self.pull_request


class _Gateway:
    def __init__(self, state: str, pull_request: dict[str, object] | None) -> None:
        self.state = state
        self.git = _Git(pull_request)

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "state": self.state}


def test_a_continuation_stops_before_a_pr_when_the_issue_pr_has_merged() -> None:
    events: list[dict[str, object]] = []
    gateway = _Gateway("open", {"number": 1398, "state": "merged"})
    with pytest.raises(_StoppedError, match="PR #1398 has merged"):
        stop_after_merge(gateway, "1395", emit=events.append, error=_StoppedError)
    assert gateway.git.opened == []


def test_a_continuation_stops_when_the_issue_is_closed() -> None:
    gateway = _Gateway("closed", None)
    with pytest.raises(_StoppedError, match="the issue is closed"):
        stop_after_merge(gateway, "1377", emit=lambda _event: None, error=_StoppedError)


def test_an_open_issue_without_a_merged_pr_may_open_one() -> None:
    gateway = _Gateway("open", {"number": 1400, "state": "open"})
    stop_after_merge(gateway, "1400", emit=lambda _event: None, error=_StoppedError)
    assert merged_pr({"state": "open"}, None) is None


def test_the_stop_is_written_to_the_trace_with_the_merged_pr() -> None:
    events: list[dict[str, object]] = []
    gateway = _Gateway("closed", {"number": 1378, "state": "merged"})
    with pytest.raises(_StoppedError):
        stop_after_merge(gateway, "1377", emit=events.append, error=_StoppedError)
    assert [event["event_type"] for event in events] == [DONE_ELSEWHERE_EVENT]
    assert events[0]["payload"] == {"issue": "1377", "pr": 1378, "reason": "PR #1378 has merged"}


def test_the_stopped_work_stays_on_its_branch() -> None:
    gateway = _Gateway("closed", {"number": 1378, "state": "merged"})
    with pytest.raises(_StoppedError, match="the work stays on its branch"):
        stop_after_merge(gateway, "1377", emit=lambda _event: None, error=_StoppedError)
    assert gateway.git.deleted == []
