"""A label dev-org does not know never changes what the loop does (BOARD-R11, issue #5667).

Four labels once kept a ready issue from ever being picked, though the owner
had marked it ready. The owner holds work back with ``needs:human`` instead.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from dev_org.model.board.board import BoardIssue, eligible, pick, select, slice_reasons, wait_reasons

_FORMER_HOLDS = ("area:policy", "area:mandate", "policy", "mandate")
_BODY = """## Why

The shop needs it.

## Acceptance criteria

- [ ] 1. It works. Test: `test_it_works`.

## Expected files

- src/{number}.py

## Depends on

- nothing
"""


def _ready(number: str, *extra: str, prio: int = 2) -> BoardIssue:
    """A ready delivery that nothing holds, with the extra labels on it."""
    return BoardIssue(
        external_id=number,
        title=f"Issue {number}",
        labels=frozenset({"type:delivery", "ready", f"prio:{prio}", *extra}),
        body=_BODY.format(number=number),
    )


def _picked(issues: list[BoardIssue]) -> list[str | None]:
    """What the loop's pick and the operator's report of the next issue each choose."""
    return [chosen.external_id if chosen else None for chosen in (pick(issues), select(issues))]


@pytest.mark.parametrize("label", _FORMER_HOLDS)
def test_a_policy_or_mandate_label_does_not_hold_a_ready_issue(label: str) -> None:
    labelled = _ready("20", label)
    assert eligible(labelled) is None
    assert slice_reasons(labelled) == []
    # Its normal place: after a more urgent issue, before a later one of the same priority.
    assert _picked([_ready("21"), labelled]) == ["20", "20"]
    assert _picked([_ready("21", prio=1), labelled]) == ["21", "21"]


@pytest.mark.parametrize("extra", [(), *((label,) for label in _FORMER_HOLDS)])
def test_needs_human_still_holds_a_policy_issue(extra: tuple[str, ...]) -> None:
    held = _ready("20", "needs:human", *extra)
    assert wait_reasons(held) == ["it needs a human decision"]
    assert "it needs a human decision" in slice_reasons(held)
    assert _picked([held]) == [None, None]
    assert _picked([held, _ready("21")]) == ["21", "21"]


_STATES: dict[str, dict[str, Any]] = {
    "clear": {},
    "not ready": {"labels": frozenset({"type:delivery", "prio:2"})},
    "needs human": {"labels": frozenset({"type:delivery", "prio:2", "ready", "needs:human"})},
    "epic": {"labels": frozenset({"type:epic", "ready"})},
    "open pull request": {"has_open_pr": True},
    "no body": {"body": ""},
}


@pytest.mark.parametrize("label", [*_FORMER_HOLDS, "area:shop", "good first issue"])
@pytest.mark.parametrize("state", sorted(_STATES))
def test_an_unknown_label_changes_nothing(state: str, label: str) -> None:
    plain = dataclasses.replace(_ready("20"), **_STATES[state])
    labelled = dataclasses.replace(plain, labels=plain.labels | {label})
    other = _ready("21")
    assert wait_reasons(labelled) == wait_reasons(plain)
    assert slice_reasons(labelled) == slice_reasons(plain)
    assert _picked([other, labelled]) == _picked([other, plain])
