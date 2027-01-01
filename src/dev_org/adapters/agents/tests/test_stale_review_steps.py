"""Asking a reviewer to look again happens in small steps, and decides as before (issue #2583)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.merge.gate import stale_review
from dev_org.core.merge.gate.stale_review import ask_again

_LIMIT = 10
_OLD, _NEW = "a" * 40, "b" * 40
_BLOCKED: dict[str, object] = {"user": "roy", "state": "CHANGES_REQUESTED", "commit_id": _OLD}
_GREEN: dict[str, object] = {"state": "blocked", "failed_checks": []}
_KEY = ("7", _NEW, "roy")
_REVIEWS, _STATUS, _REQUEST = "pr_reviews", "pr_merge_status", "request_reviewers"


@dataclass
class _Gateway:
    """Answers the two reads, and notes every call in order."""

    reviews: list[dict[str, object]]
    status: dict[str, object]
    refuses: bool
    calls: list[str] = field(default_factory=list)

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        self.calls.append(_REVIEWS)
        return self.reviews

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        self.calls.append(_STATUS)
        return self.status

    def request_reviewers(self, *, pr: str, reviewers: list[str]) -> None:
        del pr, reviewers
        self.calls.append(_REQUEST)
        if self.refuses:
            raise RuntimeError


@dataclass(frozen=True)
class _Case:
    """One reason to leave the reviewer alone; the defaults alone would ask."""

    calls: tuple[str, ...]
    marked: bool
    snapshot: dict[str, object] = field(default_factory=dict)
    review: dict[str, object] = field(default_factory=dict)
    status: dict[str, object] = field(default_factory=dict)
    asked: frozenset[tuple[str, str, str]] = frozenset()
    refuses: bool = False


_CASES = {
    "draft": _Case((), marked=False, snapshot={"draft": True}),
    "no blocking finding": _Case((), marked=False, snapshot={"blocking_findings": 0}),
    "no stale review": _Case((_REVIEWS,), marked=False, review={"commit_id": _NEW}),
    "failed checks": _Case((_REVIEWS, _STATUS), marked=True, status={"failed_checks": ["test"]}),
    "conflict with main": _Case((_REVIEWS, _STATUS), marked=True, status={"state": "dirty"}),
    "already asked": _Case((_REVIEWS, _STATUS), marked=True, asked=frozenset({_KEY})),
    "a refused request": _Case((_REVIEWS, _STATUS, _REQUEST), marked=True, refuses=True),
}


def _refuse(**_: object) -> None:
    raise OSError


def _run(case: _Case) -> tuple[_Gateway, dict[str, object], set[tuple[str, str, str]], list[object]]:
    gateway = _Gateway([_BLOCKED | case.review], _GREEN | case.status, case.refuses)
    snapshot = {"number": "7", "head_sha": _NEW, "blocking_findings": 1} | case.snapshot
    asked, events = set(case.asked), list[object]()
    (marked,) = ask_again([snapshot], gateway, lambda kind, data: events.append((kind, data)), asked)
    return gateway, marked, asked, events


@pytest.mark.parametrize("reason", _CASES)
def test_each_reason_not_to_ask_again_is_kept(reason: str) -> None:
    case = _CASES[reason]
    gateway, marked, asked, events = _run(case)
    assert tuple(gateway.calls) == case.calls
    assert marked.get("review_stale", False) is case.marked
    assert asked == case.asked
    assert events == []


def test_without_any_of_the_reasons_the_reviewer_is_asked() -> None:
    gateway, marked, asked, events = _run(_Case((), marked=True))
    assert gateway.calls == [_REVIEWS, _STATUS, _REQUEST]
    assert marked["review_stale"] is True
    assert asked == {_KEY}
    assert events == [("merge.review_asked_again", {"pr": "7", "reviewers": ["roy"], "head_sha": _NEW})]


def test_no_function_in_the_stale_review_step_is_over_ten() -> None:
    path = Path(stale_review.__file__)
    facts = PythonAdapter().read(path.parents[2], path)
    steps = {function.name: function.complexity or 0 for function in facts.functions or ()}
    assert {"ask_again", "stale_reviewers"} <= steps.keys()
    assert {name: count for name, count in steps.items() if count > _LIMIT} == {}


@pytest.mark.parametrize(
    ("missing", "calls"),
    [(_REVIEWS, []), (_STATUS, [_REVIEWS]), (_REQUEST, [_REVIEWS, _STATUS])],
)
@pytest.mark.parametrize("broken", [None, _refuse])
def test_a_gateway_that_cannot_answer_asks_nobody(missing: str, calls: list[str], broken: object) -> None:
    gateway = _Gateway([_BLOCKED], _GREEN, refuses=False)
    setattr(gateway, missing, broken)
    asked = set[tuple[str, str, str]]()
    snapshot: dict[str, object] = {"number": "7", "head_sha": _NEW, "blocking_findings": 1}
    (after,) = ask_again([snapshot], gateway, None, asked)
    assert gateway.calls == calls
    assert after.get("review_stale", False) is (_REVIEWS in calls)
    assert asked == set()
