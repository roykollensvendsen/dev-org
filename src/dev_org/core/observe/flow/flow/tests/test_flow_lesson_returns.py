"""A returning problem reopens the lesson issue it already has (issue #4481).

The real GitHub adapter runs here; only its calls to GitHub are answered from
memory, in pages of the size GitHub gives.
"""

from __future__ import annotations

import urllib.parse
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.core.delivery.failures.issue_diagnosis import IssueDiagnosis
from dev_org.core.observe.flow.flow import response as flow_response
from dev_org.core.observe.flow.flow.diagnosis import Diagnosis, Finding
from dev_org.core.observe.flow.flow.lesson_returns import RETURN_MARKER, ReturnsBoard
from dev_org.core.observe.flow.flow.rate import DROPPED
from dev_org.core.observe.flow.flow.response import FlowResponse, Response

#: When issue #4171 and issue #4382 were filed, from the falls their bodies name.
FIRST = datetime(2026, 12, 25, 10, 3, tzinfo=UTC)
SECOND = datetime(2026, 12, 25, 18, 9, tzinfo=UTC)
MODEL = "engy/deepseek-v4-flash-0731"
WORDS = "the returned bundle adds no commit"
#: The rows GitHub gives when a caller asks for no page size.
DEFAULT_ROWS = 30


class _GitHub(GitHubAdapter):
    """The GitHub adapter over issues kept in memory, newest first and in pages, as GitHub answers."""

    def __init__(self) -> None:
        super().__init__(app_id=1, private_key_path=Path("unused.pem"), repo="o/r")
        self.now = FIRST
        self.issues: dict[int, dict[str, Any]] = {}
        self.comments: dict[int, list[str]] = {}
        self.fixes: dict[int, list[dict[str, Any]]] = {}

    def _open(self, number: int, body: dict[str, Any]) -> dict[str, Any]:
        labels = [{"name": name} for name in body.get("labels", ())]
        self.issues[number] = {**body, "number": number, "labels": labels, "state": "open"}
        self.comments[number] = []
        return self.issues[number]

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        if path.endswith("/issues"):
            return self._open(max(self.issues, default=4170) + 1, body or {})
        number = int(path.split("/")[5])  # /repos/o/r/issues/<number>...
        if path.endswith("/comments"):
            self.comments[number].append(str((body or {})["body"]))
            return {}
        assert method == "PATCH"
        self.issues[number].update(body or {})
        return self.issues[number]

    def _api_list(
        self, method: str, path: str, *, body: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        del body
        if method == "DELETE":
            return self._unlabel(path)
        url = urllib.parse.urlparse(path)
        query = dict(urllib.parse.parse_qsl(url.query))
        size, page = int(query.get("per_page", DEFAULT_ROWS)), int(query.get("page", 1))
        return self._rows(url.path, query)[size * (page - 1) : size * page]

    def _unlabel(self, path: str) -> list[dict[str, Any]]:
        number, label = path.split("/issues/")[1].split("/labels/")
        issue = self.issues[int(number)]
        issue["labels"] = [kept for kept in issue["labels"] if kept["name"] != label]
        return issue["labels"]

    def _rows(self, path: str, query: dict[str, str]) -> list[dict[str, Any]]:
        if path.endswith("/comments"):
            return [{"body": text} for text in self.comments[int(path.split("/")[-2])]]
        found = [issue for issue in self.issues.values() if issue["state"] == query["state"]]
        if "labels" in query:
            found = [issue for issue in found if query["labels"] in self.labels(issue["number"])]
        return sorted(found, key=lambda issue: -issue["number"])

    def _graphql(self, query: str, variables: dict[str, object] | None = None) -> dict[str, Any]:
        assert "closedByPullRequestsReferences" in query
        nodes = self.fixes.get(int(str((variables or {})["number"])), [])
        return {"repository": {"issue": {"closedByPullRequestsReferences": {"nodes": nodes}}}}

    def labels(self, number: int) -> set[str]:
        return {label["name"] for label in self.issues[number]["labels"]}

    def add_other_issues(self, count: int) -> None:
        """The other work filed on the board since the lesson."""
        for _ in range(count):
            self._open(max(self.issues) + 1, {"title": "Other work", "body": "", "labels": ("prio:1",)})

    def lessons(self) -> list[int]:
        return [n for n, issue in self.issues.items() if str(issue["title"]).startswith("Lesson:")]

    def close(self, number: int, at: datetime, pull: int, reason: str = "completed") -> None:
        """A merged pull request closes the issue."""
        self.issues[number].update(state="closed", closed_at=f"{at:%Y-%m-%dT%H:%M:%SZ}", state_reason=reason)
        fix = {"number": pull, "title": f"fix: Try {pull}", "merged": True}
        self.fixes.setdefault(number, []).append(fix)


def _failed_calls(model: str = MODEL, attempt: str = "a-t-GH-4084-ad4f7e4d5f34") -> Finding:
    """The finding issue #4171 was filed for, or the same kind on another model."""
    evidence = {"count": 1, "failure": "engine_failed", "model": model, "provider_words": {attempt: WORDS}}
    summary = f"1 attempts ended unfinished on a failed model call: {model}, engine failed"
    return Finding("model-calls-fail", summary, (4084,), (attempt,), evidence)


def _failing_test(name: str) -> Finding:
    return Finding("same-test-fails", f"{name} failed", (1, 2), ("a-1", "a-2"), {"test": name, "count": 2})


def _fall(
    github: GitHubAdapter, monkeypatch: pytest.MonkeyPatch, at: datetime, *findings: Finding
) -> Response:
    """One merge-rate fall at ``at`` whose diagnosis finds ``findings``."""
    diagnosis = Diagnosis(at - timedelta(hours=2), at, {}, (), findings)
    monkeypatch.setattr(flow_response, "diagnose", lambda *_a, **_k: diagnosis)
    result = FlowResponse(read=list, board=github, investigate=lambda _brief: None).on_event(DROPPED, {}, at)
    assert result is not None
    return result


def test_replaying_4171_and_4382_sees_one_issue(monkeypatch: pytest.MonkeyPatch) -> None:
    """The second fall came with over a page of newer issues; the open lesson is still found."""
    github = _GitHub()
    _fall(github, monkeypatch, FIRST, _failed_calls())
    assert github.lessons() == [4171]
    github.add_other_issues(210)
    again = _fall(github, monkeypatch, SECOND, _failed_calls(attempt="a-t-GH-4258-83885a6b4532"))
    assert github.lessons() == [4171]
    assert list(again.commented.values()) == ["4171"]
    assert "a-t-GH-4258-83885a6b4532" in github.comments[4171][0]


def test_a_returning_problem_reopens_its_closed_lesson(monkeypatch: pytest.MonkeyPatch) -> None:
    github = _GitHub()
    _fall(github, monkeypatch, FIRST, _failed_calls())
    github.add_other_issues(120)
    github.close(4171, FIRST + timedelta(hours=1), pull=4200)
    again = _fall(github, monkeypatch, SECOND, _failed_calls(attempt="a-new"))
    assert list(again.reopened.values()) == ["4171"]
    assert not again.filed
    assert github.lessons() == [4171]
    assert github.issues[4171]["state"] == "open"
    (comment,) = github.comments[4171]
    assert "It has returned once" in comment
    assert "a-new" in comment
    assert "ready" not in comment


@pytest.mark.parametrize(
    ("first", "other"),
    [
        (_failed_calls(), _failed_calls("engy/glm-5.2")),
        (_failing_test("tests/test_a.py::test_1"), _failing_test("tests/test_a.py::test_2")),
    ],
)
def test_another_cause_of_the_same_kind_gets_its_own_issue(
    first: Finding, other: Finding, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whether the earlier lesson is closed or open, and when one fall shows both causes."""
    github = _GitHub()
    _fall(github, monkeypatch, FIRST, first)
    github.close(4171, FIRST + timedelta(hours=1), pull=4200)
    _fall(github, monkeypatch, SECOND, other)
    assert github.issues[4171]["state"] == "closed"
    assert github.lessons() == [4171, 4172]
    both = _GitHub()
    assert len(_fall(both, monkeypatch, FIRST, first, other).filed) == 2


@pytest.mark.parametrize(
    ("days", "reason", "lessons"),
    [(13.9, "completed", [4171]), (14.1, "completed", [4171, 4172]), (1, "duplicate", [4171, 4172])],
)
def test_only_a_lately_closed_lesson_of_its_own_comes_back(
    days: float, reason: str, lessons: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    github = _GitHub()
    _fall(github, monkeypatch, FIRST, _failed_calls())
    github.close(4171, FIRST, pull=4200, reason=reason)
    _fall(github, monkeypatch, FIRST + timedelta(days=days), _failed_calls())
    assert github.lessons() == lessons


def test_the_third_return_loses_ready_and_lists_the_earlier_fixes(monkeypatch: pytest.MonkeyPatch) -> None:
    github, test = _GitHub(), _failing_test("tests/test_a.py::test_1")
    _fall(github, monkeypatch, FIRST, test)
    ready = ["ready" in github.labels(4171)]
    for day in (1, 2, 3):
        github.close(4171, FIRST + timedelta(days=day), pull=4200 + day)
        _fall(github, monkeypatch, FIRST + timedelta(days=day, hours=1), test)
        ready.append("ready" in github.labels(4171))
    assert ready == [True, True, True, False]
    assert github.lessons() == [4171]
    second, third = github.comments[4171][1:]
    assert "Earlier fixes" not in second
    assert "It has returned 3 times" in third
    assert [f"PR #{n}: fix: Try {n}" in third for n in (4201, 4202, 4203)] == [True] * 3


def test_a_lesson_is_not_picked_before_its_comment_stands(monkeypatch: pytest.MonkeyPatch) -> None:
    """When GitHub refuses the comment, the lesson stays closed and no new issue is filed."""
    github = _GitHub()
    _fall(github, monkeypatch, FIRST, _failed_calls())
    github.close(4171, FIRST, pull=4200)

    def refuse(_number: str, _body: str) -> None:
        msg = "github api POST -> 502"
        raise RuntimeError(msg)

    monkeypatch.setattr(github, "add_issue_comment", refuse)
    with pytest.raises(RuntimeError, match="502"):
        _fall(github, monkeypatch, SECOND, _failed_calls())
    assert github.issues[4171]["state"] == "closed"
    assert github.lessons() == [4171]


def _refused_attempts(day: int) -> list[dict[str, object]]:
    """Three attempts of issue #1040 on one day, each ended by a guard refusal after 15 minutes."""
    refused = {"pr_opened": False, "reason": "the credential guard refused the command"}
    return [
        {
            "event_type": kind,
            "task_id": "t-GH-1040",
            "attempt_id": f"a-{day}-{n}",
            "occurred_at": (FIRST + timedelta(days=day, minutes=20 * n + ran)).isoformat(),
            "payload": payload,
        }
        for n in range(3)
        for kind, ran, payload in (("delivery.started", 0, {}), ("delivery.ended", 15, refused))
    ]


def test_an_issues_own_diagnosis_reopens_the_lesson_too() -> None:
    github, events = _GitHub(), list[tuple[str, dict[str, object]]]()
    github.issues[1040] = {"number": 1040, "title": "Work", "labels": [], "state": "open"}
    github.comments[1040] = []

    def diagnose_day(day: int) -> None:
        records = _refused_attempts(day)
        IssueDiagnosis(
            read=lambda: records, board=github, emit=lambda k, p: events.append((k, p))
        ).after_delivery(1040)

    diagnose_day(0)
    (lesson,) = github.lessons()
    github.close(lesson, FIRST + timedelta(hours=1), pull=4200)
    diagnose_day(1)
    assert github.lessons() == [lesson]
    assert github.issues[lesson]["state"] == "open"
    assert github.comments[lesson][0].startswith(RETURN_MARKER)
    assert events[-1][1]["reopened"] == {"guard-ended-delivery": str(lesson)}


def test_the_github_adapter_offers_what_a_return_needs() -> None:
    assert isinstance(_GitHub(), ReturnsBoard)
