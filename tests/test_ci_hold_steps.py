"""What holding a CI-changing pull request does, case by case (issue #2629).

The hold was split into small steps. This pins the returned snapshot, the
remembered commits and the calls made to GitHub for each case, so the split
is proven to keep the same answers.
"""

from __future__ import annotations

import ast
import pathlib
from dataclasses import dataclass, field

import pytest

from dev_org.agents.quality_python import complexity
from dev_org.core import ci_hold

HEAD = "aaa111"
OLD = "old000"
WORKFLOW = ".github/workflows/checks.yml"
LABEL = ("label", "1529", "needs:human")
DISARM = ("disarm", "1529")
READ = ("reviews", "1529")

#: What the hold adds to the snapshot it was given.
HELD: dict[str, object] = {"needs_human": True, "auto_merge_armed": False, "ci_hold": True}
RELEASED: dict[str, object] = {"ci_hold": False, "ci_released": HEAD}


class _GitHub:
    """Records every call; ``reviews`` is the answer, or the error reading it raises."""

    repo = "owner/dev-org"

    def __init__(self, reviews: object) -> None:
        self.reviews = reviews
        self.calls: list[tuple[str, ...]] = []

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.calls.append(("label", external_id, label))

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.calls.append(("disarm", pr))

    def pr_reviews(self, *, pr: str) -> object:
        self.calls.append(("reviews", pr))
        if isinstance(self.reviews, Exception):
            raise self.reviews
        return self.reviews


def _review(user: str = "owner", state: str = "APPROVED", commit: str = HEAD) -> dict[str, object]:
    return {"user": user, "state": state, "commit_id": commit}


@dataclass(frozen=True)
class _Case:
    """One pull request before the hold, and what the hold must answer, remember and call."""

    added: dict[str, object]
    calls: list[tuple[str, ...]]
    held: str = ""
    released: str = ""
    given: dict[str, object] = field(default_factory=dict)
    reviews: object = ()
    held_before: str = ""
    released_before: str = ""


LABELLED: dict[str, object] = {"labels": [{"name": "Needs:Human"}]}

CASES = {
    "a change outside CI": _Case(
        given={"changed_paths": ["src/a.py"], "auto_merge_armed": True}, added={}, calls=[]
    ),
    "unknown changed paths": _Case(given={"changed_paths": None}, added={}, calls=[]),
    "a first hold": _Case(added=HELD, calls=[READ, LABEL], held=HEAD),
    "a hold already labelled": _Case(given=LABELLED, added=HELD, calls=[READ], held=HEAD),
    "a hold with auto-merge on": _Case(
        given={"auto_merge_armed": True}, added=HELD, calls=[READ, LABEL, DISARM], held=HEAD
    ),
    "a hold with no known commit": _Case(
        given={"head_sha": None}, reviews=[_review(commit="")], added=HELD, calls=[LABEL]
    ),
    "a number under its other name": _Case(
        given={"number": None, "pr": 1529}, added=HELD, calls=[READ, LABEL], held=HEAD
    ),
    "a label the owner removed": _Case(held_before=HEAD, added=RELEASED, calls=[], held=HEAD, released=HEAD),
    "a label removed on an older commit": _Case(held_before=OLD, added=HELD, calls=[READ, LABEL], held=HEAD),
    "a commit released before": _Case(
        given=LABELLED, released_before=HEAD, added=RELEASED, calls=[], released=HEAD
    ),
    "the owner's approval on this commit": _Case(
        given=LABELLED,
        reviews=["not a review", _review(state="approved")],
        added=RELEASED,
        calls=[READ],
        released=HEAD,
    ),
    "the owner's approval on an older commit": _Case(
        reviews=[_review(commit=OLD)], added=HELD, calls=[READ, LABEL], held=HEAD
    ),
    "an approval by someone else": _Case(
        reviews=[_review(user="reviewer")], added=HELD, calls=[READ, LABEL], held=HEAD
    ),
    "the owner asking for changes": _Case(
        reviews=[_review(state="CHANGES_REQUESTED")], added=HELD, calls=[READ, LABEL], held=HEAD
    ),
    "reviews that cannot be read": _Case(
        reviews=RuntimeError("GitHub is down"), added=HELD, calls=[READ, LABEL], held=HEAD
    ),
    "reviews that are no list": _Case(reviews=None, added=HELD, calls=[READ, LABEL], held=HEAD),
}


@pytest.mark.parametrize("case", CASES.values(), ids=CASES.keys())
def test_the_hold_answers_remembers_and_calls_the_same(case: _Case, tmp_path: pathlib.Path) -> None:
    memory = ci_hold.HoldMemory(tmp_path / "ci-hold.json")
    if case.held_before:
        memory.hold("1529", case.held_before)
    if case.released_before:
        memory.release("1529", case.released_before)
    github = _GitHub(case.reviews)
    snapshot = {"number": 1529, "head_sha": HEAD, "labels": [], "changed_paths": [WORKFLOW], **case.given}
    before = dict(snapshot)

    answer = ci_hold.hold(snapshot, github, memory=memory)

    # a held answer names the head it was held at before, for the stall watch (issue #4200)
    told = {"ci_held_at": case.held_before} if case.added is HELD else {}
    assert answer == {**before, **case.added, **told}
    assert snapshot == before
    assert (memory.held_at("1529"), memory.released_at("1529")) == (case.held, case.released)
    assert github.calls == case.calls


def test_each_step_of_the_hold_is_its_own_function_within_complexity_ten() -> None:
    """Reading the facts, putting the hold in place and judging a review stand on their own."""
    tree = ast.parse(pathlib.Path(ci_hold.__file__).read_text(encoding="utf-8"))
    found = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}

    assert {"_read_facts", "_put_in_place", "_approves"} <= found.keys()
    assert {name: score for name, score in found.items() if score > 10} == {}
