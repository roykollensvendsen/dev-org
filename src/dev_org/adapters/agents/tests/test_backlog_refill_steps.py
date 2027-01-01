"""How the refill chooses which drafts to file, one answer at a time (issue #2827)."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.model.backlog import backlog_refill
from dev_org.model.backlog.backlog_refill import Candidate, DraftMend, RefillPlan, plan_mended, plan_refill
from dev_org.model.board.board import BoardIssue

_LIMIT = 10
_FLIGHT, _PR, _READY = "flight.py", "pr.py", "ready.py"
_LONG = "x" * 61
_CRITERION = "- [ ] 1. It works."
_FAULT = "no acceptance criteria"
_NOT_READY = f"it fails ready-check: {_FAULT}"
_HELD = "the triage would hold it: a title of 61 characters, at most 60"
_IN_FLIGHT = "its files overlap a delivery in flight"
_IN_PR = "its files overlap an open pull request"
_IN_READY = "its files overlap another free ready issue"


def _body(*files: str, criterion: str = _CRITERION) -> str:
    listed = "\n".join(f"- {name}" for name in files)
    return (
        f"## Why\n\nx\n\n## Acceptance criteria\n\n{criterion}\n\n"
        f"## Expected files\n\n{listed}\n\n## Depends on\n\n- nothing\n"
    )


def _draft(title: str, *files: str, criterion: str = _CRITERION) -> Candidate:
    return Candidate(epic="100", title=title, body=_body(*files, criterion=criterion))


def _ready(number: str, *files: str) -> BoardIssue:
    return BoardIssue(number, f"issue {number}", labels=frozenset({"ready"}), body=_body(*files))


def _why(draft: Candidate) -> str:
    """Why ``draft`` alone is passed over, on a board where each kind of overlap is possible."""
    plan = plan_refill([_ready("1", _READY)], [draft], lanes=1, in_flight_files={_FLIGHT}, pr_files=[{_PR}])
    assert plan.chosen == ()
    [(passed, why)] = plan.passed_over
    assert passed == draft
    return why


@pytest.mark.parametrize(
    ("draft", "why"),
    [
        (_draft(_LONG, "own.py"), _HELD),
        (_draft("a", _FLIGHT), _IN_FLIGHT),
        (_draft("a", _PR), _IN_PR),
        (_draft("a", _READY), _IN_READY),
        # Several hold at once: the triage, then the flight, then the pull request, then the ready issue.
        (_draft(_LONG, _FLIGHT, _PR, _READY), _HELD),
        (_draft("a", _READY, _PR, _FLIGHT), _IN_FLIGHT),
        (_draft("a", _READY, _PR), _IN_PR),
    ],
)
def test_each_reason_has_its_words_and_its_place_in_the_order(draft: Candidate, why: str) -> None:
    assert _why(draft) == why
    # The same draft without a criterion is not ready, and that comes before every other reason.
    unready = _draft(draft.title, *draft.files, criterion="")
    assert _why(unready) == _NOT_READY


def test_the_stock_the_taken_files_and_the_redrafts_steer_the_choice() -> None:
    # Filing stops when the stock is full: the last draft is neither chosen nor judged.
    drafts = [_draft("a", "a.py"), _draft("b", "b.py"), _draft("late", _FLIGHT)]
    plan = plan_refill([_ready("1", _READY)], drafts[1:], lanes=1, in_flight_files={_FLIGHT})
    assert plan == RefillPlan(target=2, free=1, chosen=(drafts[1],))
    stock = [_ready("1", "c.py"), _ready("2", "d.py")]
    assert plan_refill(stock, drafts, lanes=1) == RefillPlan(target=2, free=2)

    # A chosen draft's files block a later draft on the same files, but a passed one's do not.
    held, first = _draft(_LONG, "x.py"), _draft("first", "x.py", "y.py")
    second, clear = _draft("second", "y.py"), _draft("clear", "z.py")
    plan = plan_refill([], [held, first, second, clear], lanes=1)
    assert plan.chosen == (first, clear)
    assert plan.passed_over == ((held, _HELD), (second, _IN_READY))

    # A redrafted slice is reported as its second draft with its first draft's fault.
    bad, worse = _draft("bad", "a.py", criterion=""), _draft("worse", "b.py", criterion="")
    good = _draft("bad", "a.py")
    mend = DraftMend(redraft=lambda draft, _fault: good if draft.title == "bad" else None)
    plan = plan_mended([], [bad, worse], lanes=1, mend=mend)
    assert plan.chosen == (good,)
    assert plan.redrafted == ((good, _FAULT), (worse, _FAULT))
    twice = f"it fails ready-check: {_FAULT}; sent back once, it still fails: {_FAULT}"
    assert plan.passed_over == ((worse, twice),)


def test_no_function_of_the_refill_is_over_complexity_ten() -> None:
    """Every function is measured the way the quality report does."""
    path = Path(backlog_refill.__file__)
    facts = PythonAdapter().read(path.parents[3], path)
    counts = {f.name: f.complexity or 0 for f in facts.functions or ()}

    assert "_plan" in counts
    assert {name: count for name, count in counts.items() if count > _LIMIT} == {}
