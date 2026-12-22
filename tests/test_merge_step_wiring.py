"""The loop's merge step is built in one place, its parts in a fixed order (issue #2798)."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, cast

import pytest

from dev_org import quality_refresh
from dev_org.commands import merge_step_wiring, workspace_round
from dev_org.core import ready_on_ci_round, stranded_drafts
from dev_org.core.merge_timer import MergeTimer
from dev_org.loop_wiring import merge_pass

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.gateway.github import GitHubAdapter

_IN_ORDER = [
    "sweep failed pull requests",
    "adopt stray drafts",
    "look at drafts waiting on CI",
    "merge pass",
    "clean up worktrees",
    "refresh quality",
]


def _noting(ran: list[str], name: str, result: object = None) -> Callable[..., object]:
    """A stand-in that takes anything and notes that it ran."""

    def part(*_args: object, **_kwargs: object) -> object:
        ran.append(name)
        return result

    return part


class _Refresher:
    def __init__(self, ran: list[str]) -> None:
        self.maybe_start = _noting(ran, "refresh quality")


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The parts that ran, each one a stand-in; the code that orders them is the real one."""
    names: list[str] = []
    sweep, adopt, look, merge, clean, _ = _IN_ORDER
    monkeypatch.setattr(merge_step_wiring, "loop_red_sweep", lambda _board, _emit: _noting(names, sweep))
    monkeypatch.setattr(stranded_drafts, "adopt_orphans", _noting(names, adopt))
    monkeypatch.setattr(ready_on_ci_round.WAITING, "all", lambda: ["a waiting draft"])
    monkeypatch.setattr(ready_on_ci_round, "look_round", _noting(names, look))
    monkeypatch.setattr(merge_pass, "loop_merge_pass", lambda *_a, **_k: _noting(names, merge, "merged #1"))
    monkeypatch.setattr(workspace_round, "WorkspaceRound", lambda *_a: _noting(names, clean))
    monkeypatch.setattr(quality_refresh, "loop_refresher", lambda _workspace: _Refresher(names))
    return names


def _board(_repo: str) -> GitHubAdapter:
    return cast("GitHubAdapter", object())


def _build(
    *, loop: bool, events: list[tuple[str, dict[str, object]]]
) -> tuple[Callable[[], object] | None, MergeTimer | None]:
    args = argparse.Namespace(repo="owner/repo", loop=loop)
    return merge_step_wiring.step_and_timer(
        args, lambda kind, payload: events.append((kind, payload)), _board, _board
    )


def test_the_parts_run_in_order_and_only_a_continuous_loop_gets_a_timer(ran: list[str]) -> None:
    """A single look gets the step itself; a continuous loop gets the same step on a timer."""
    events: list[tuple[str, dict[str, object]]] = []
    step, no_timer = _build(loop=False, events=events)
    assert no_timer is None
    assert step is not None
    assert ran == []  # building the step runs none of its parts
    assert step() == "merged #1"
    assert ran == _IN_ORDER

    ran.clear()
    no_step, timer = _build(loop=True, events=events)
    assert no_step is None
    assert isinstance(timer, MergeTimer)
    assert timer.run_if_due()
    assert ran == _IN_ORDER
    assert events == [("loop.merge", {"pass": "merged #1"})]
