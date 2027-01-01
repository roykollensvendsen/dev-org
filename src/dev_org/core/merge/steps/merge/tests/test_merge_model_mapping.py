"""Reading a pull request from GitHub's data keeps the same record (issue #2537).

Each row feeds one mapping through ``pull_request_from_mapping`` and names the
record it must give, so splitting the function into small readers cannot
change what the merge decision sees.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.merge.steps.merge import model
from dev_org.core.merge.steps.merge.model import PullRequest, pull_request_from_mapping

CASES: list[tuple[str, dict[str, object], PullRequest]] = [
    ("empty", {}, PullRequest(number="")),
    (
        "draft from GitHub's names",
        {"pr": 7, "isDraft": True, "headRefName": "devorg-7", "author_login": "worker-1", "headRefOid": "a"},
        PullRequest(number="7", draft=True, branch="devorg-7", author="worker-1", head_sha="a"),
    ),
    (
        "merged with labels and files",
        {
            "number": 9,
            "title": "t",
            "merged": True,
            "labels": [{"name": "partial"}, "needs:human", {"name": None}],
            "is_protected": True,
            "protected_class_name": "specification",
            "updatedAt": "2026-12-01T00:00:00Z",
        },
        PullRequest(
            number="9",
            title="t",
            merged=True,
            labels=frozenset({"partial", "needs:human", ""}),
            protected=True,
            protected_class="specification",
            updated_at="2026-12-01T00:00:00Z",
        ),
    ),
    (
        "missing checks",
        {"number": 1, "required_checks": False, "strict_up_to_date": None},
        PullRequest(number="1", required_checks=False, strict_up_to_date=False),
    ),
    (
        "missing reviews",
        {"number": 2, "approvals": None, "required_reviews": "x", "blocking_reviews": 3},
        PullRequest(number="2", approvals=0, required_reviews=0, blocking_findings=3),
    ),
    (
        "unknown review state",
        {"number": 3, "review": "WEIRD", "review_stale": 1, "blocking_findings": "2", "approvals": True},
        PullRequest(number="3", review_present=True, review_stale=True, blocking_findings=2, approvals=1),
    ),
    (
        "held, armed and risky",
        {
            "number": 4,
            "is_held": True,
            "is_auto_merge_armed": True,
            "risk_class": "high",
            "is_partial": True,
            "likeness_wait": True,
            "implementer": "worker-1",
            "main_sha": "m",
            "review_required": True,
            "protected_class": "",
            "protected_class_name": "",
        },
        PullRequest(
            number="4",
            needs_human=True,
            auto_merge_armed=True,
            risk="high",
            partial=True,
            likeness_wait=True,
            implementer="worker-1",
            main_sha="m",
            review_required=True,
            protected_class="",
        ),
    ),
]


@pytest.mark.parametrize(("data", "expected"), [(d, e) for _, d, e in CASES], ids=[n for n, _, _ in CASES])
def test_mapping_gives_the_same_record(data: dict[str, object], expected: PullRequest) -> None:
    assert pull_request_from_mapping(data) == expected


def test_the_reader_and_its_helpers_stay_under_complexity_ten() -> None:
    package = pathlib.Path(model.__file__).parent
    measured: dict[str, int] = {}
    for name in ("model.py", "model_fields.py"):
        tree = ast.parse((package / name).read_text(encoding="utf-8"))
        funcs = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
        measured.update({f"{name}:{f.name}": complexity(f) for f in funcs})
    assert measured["model.py:pull_request_from_mapping"] <= 10
    assert all(measured[f"model_fields.py:{n}"] <= 10 for n in ("first", "text", "flag"))
